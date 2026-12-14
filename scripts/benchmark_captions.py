"""Measure a full captioned Reelio export on a synthetic 1080p timeline."""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from multiprocessing import get_context
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic

from reelio_core.cut import AddClip, apply_cut
from reelio_core.models import Project, ProjectSettings, TextElement
from reelio_core.probe import probe_media
from reelio_core.typography import add_text, caption_style
from reelio_render.control import RenderControl, render_control
from reelio_render.ffmpeg import build_plan, render_mp4
from reelio_render.subtitles import build_ass


def similarity(source, output, plan):
    # Decode all frames against a direct scale and libass reference. No
    # intermediate compression is applied to the reference picture.
    (source.parent / "reference.ass").write_text(
        build_ass(plan.text, plan.resolution), encoding="utf-8"
    )
    frames = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-xerror",
            "-ss",
            "0.5",
            "-threads",
            "2",
            "-i",
            str(source),
            "-threads",
            "2",
            "-i",
            str(output.resolve()),
            "-filter_complex_threads",
            "1",
            "-filter_complex",
            (
                "[0:v]trim=end=6,fps=30,scale=1920:1080,format=yuv420p,ass=reference.ass[ref];"
                "[1:v][ref]ssim=stats_file=-:shortest=1"
            ),
            "-an",
            "-f",
            "null",
            "-",
        ],
        cwd=source.parent,
        text=True,
        timeout=60,
    ).splitlines()
    assert len(frames) == 180
    return round(mean(float(line.split("All:")[1].split()[0]) for line in frames), 6)


def render(source: Path, output: Path, hardware: bool):
    import resource

    asset = probe_media(source, source.name, shutil.which("ffprobe") or "ffprobe")
    now = datetime.now(UTC)
    project = Project(
        name="Caption benchmark",
        created_at=now,
        updated_at=now,
        assets=(asset,),
        settings=ProjectSettings(),
    )
    project = project.model_copy(
        update={
            "timeline": apply_cut(
                project,
                AddClip(
                    asset_id=asset.id, source_start_us=500_000, source_end_us=6_500_000
                ),
            )
        }
    )
    for i, line in enumerate(
        ("One straight cut", "A caption on each beat", "Six seconds of motion")
    ):
        cue = TextElement(
            text=line,
            start_us=2_000_000 * i + 180_000,
            end_us=2_000_000 * i + 1_720_000,
            style=caption_style("bold", font_size=44),
        )
        project = project.model_copy(update={"timeline": add_text(project, cue)})
    token = render_control.set(RenderControl("performance", Event(), hardware=hardware))
    try:
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        start = monotonic()
        plan = build_plan(project)
        render_mp4(plan, lambda _: source, output)
        seconds = monotonic() - start
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
    finally:
        render_control.reset(token)
    metadata = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=width,height,avg_frame_rate,nb_frames,codec_name:format=duration",
                "-of",
                "json",
                str(output),
            ]
        )
    )
    video, audio = metadata["streams"]
    assert (
        video["width"],
        video["height"],
        video["nb_frames"],
        video["avg_frame_rate"],
    ) == (1920, 1080, "180", "30/1")
    assert video["codec_name"] == "h264" and audio["codec_name"] == "aac"
    assert float(metadata["format"]["duration"]) == 6
    pcm = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-xerror",
            "-i",
            str(output),
            "-vn",
            "-f",
            "s16le",
            "-",
        ]
    )
    print(
        json.dumps(
            {
                "encoder": "h264_nvenc" if hardware else "libx264",
                "elapsed_s": round(seconds, 3),
                "child_cpu_s": round(
                    after.ru_utime + after.ru_stime - before.ru_stime - before.ru_utime,
                    3,
                ),
                "max_child_rss_mib": round(after.ru_maxrss / 1024, 1),
                "pcm_sha256": hashlib.sha256(pcm).hexdigest(),
                "bytes": output.stat().st_size,
                "mean_ssim": similarity(source, output, plan),
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--nvenc", action="store_true")
    if not sys.platform.startswith("linux"):
        parser.error("This benchmark measures child peak RSS on Linux.")
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        source = Path(directory) / "test.mp4"
        # Generate the fixture in a separate process before measuring child RSS.
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=s=1280x720:r=30:d=7",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:sample_rate=48000:d=7",
                "-threads",
                "2",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-c:a",
                "aac",
                str(source),
            ],
            check=True,
        )
        worker = get_context("spawn").Process(
            target=render, args=(source, args.output, args.nvenc)
        )
        worker.start()
        worker.join()
        if worker.exitcode != 0:
            raise SystemExit("Caption benchmark failed.")

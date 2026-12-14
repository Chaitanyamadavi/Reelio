"""Build the approved website clips from the Phase 12 local verification media."""

import argparse
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from reelio_core.cut import AddClip
from reelio_core.models import ProjectSettings, Resolution
from reelio_core.store import ProjectStore
from reelio_render.jobs import ExportJobs


def encode(source, target, seconds, start=0):
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-ss",
            str(start),
            "-i",
            str(source),
            "-t",
            str(seconds),
            "-vf",
            "scale=640:-2,fps=24",
            "-c:v",
            "libx264",
            "-crf",
            "29",
            "-preset",
            "fast",
            "-threads",
            "2",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "64k",
            "-movflags",
            "+faststart",
            str(target),
        ],
        check=True,
    )


def poster(source, destination, seek="0.8"):
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-ss",
            seek,
            "-i",
            str(source),
            "-frames:v",
            "1",
            "-quality",
            "74",
            str(destination),
        ],
        check=True,
    )


def build(fixtures, output):
    raw = output / "clean-cut-before.mp4"
    encode(fixtures / "fixtures/birds.webm", raw, 7, 10)
    with TemporaryDirectory(prefix="reelio-skill-") as temporary:
        jobs = ExportJobs()
        try:
            projects = ProjectStore(Path(temporary))
            project = projects.create(
                "Clean Cut",
                ProjectSettings(resolution=Resolution(width=640, height=360)),
            )
            (asset,) = projects.import_generated(project.id, (raw,), lambda: None)
            for revision, (start, end) in enumerate(
                ((400_000, 2_200_000), (4_200_000, 6_600_000))
            ):
                projects.edit_timeline(
                    project.id,
                    revision,
                    AddClip(
                        asset_id=asset.id, source_start_us=start, source_end_us=end
                    ),
                )
            status = jobs.start(projects, project.id, 2)
            deadline = monotonic() + 45
            while status.status in {"queued", "running"} and monotonic() < deadline:
                sleep(0.15)
                status = jobs.get(project.id, status.id)
            if status.status != "succeeded":
                raise RuntimeError(str(status))
            encode(
                jobs.output(projects, project.id, status.id),
                output / "clean-cut.mp4",
                4.2,
            )
        finally:
            jobs.shutdown()
    encode(
        fixtures / "production/landscape-final.mp4", output / "caption-studio.mp4", 5, 5
    )
    encode(
        fixtures / "speech/speech10-preview.mp4", output / "podcast-polish.mp4", 6, 0
    )
    encode(fixtures / "production/website-final.mp4", output / "custom.mp4", 6, 0)
    for name in ("clean-cut", "caption-studio", "podcast-polish", "custom"):
        poster(output / f"{name}.mp4", output / f"{name}.webp")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.fixtures.resolve(), args.output.resolve())

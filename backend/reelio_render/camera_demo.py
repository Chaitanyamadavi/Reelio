"""Prepare and verify Camera Engine demos from a local authorized video excerpt."""

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from threading import Event
from time import monotonic
from uuid import UUID

from pydantic import BaseModel

from reelio_core.camera import movement, replace_camera
from reelio_core.camera_models import TrackingSettings
from reelio_core.cut import AddClip
from reelio_core.models import FrameRate, ProjectSettings, Resolution
from reelio_core.motion import add_motion, make_preset
from reelio_core.probe import probe_media
from reelio_core.resources import heavy_work
from reelio_core.store import ProjectStore

from .control import RenderControl, render_control
from .ffmpeg import build_plan, render_mp4
from .tracking import (
    Observation,
    TrackingRequest,
    TrackingStatus,
    analyze_subjects,
    tracking_effect,
)

ARTIFACTS = Path(__file__).resolve().parents[2] / "artifacts"
CASES = ("vertical", "talking-head", "product", "combined", "baseline")


class SavedTracking(BaseModel):
    status: TrackingStatus
    subject_id: int
    observations: tuple[Observation, ...]


def ffmpeg(*arguments, capture=False):
    return subprocess.run(
        ["ffmpeg", "-v", "error", *map(str, arguments)],
        check=True,
        capture_output=capture,
        timeout=30,
    )


async def media_chunks(path):
    with path.open("rb") as media:
        while chunk := media.read(256 * 1024):
            yield chunk


def detect(source: Path, destination: Path):
    destination.mkdir(parents=True, exist_ok=True)
    asset = probe_media(source, source.name)
    control = RenderControl("eco", Event())
    token = render_control.set(control)
    request = TrackingRequest(asset_id=asset.id, interval_us=300_000)
    start = monotonic()
    try:
        with heavy_work:
            subjects = analyze_subjects(
                asset,
                source,
                request,
                asset.duration_us,
                "ffmpeg",
                control,
                lambda *_: None,
            )
    finally:
        render_control.reset(token)
    if not subjects:
        raise RuntimeError(
            "No faces detected. Choose a short excerpt with one visible face."
        )
    subject = max(
        subjects,
        key=lambda item: sum(observation.confidence for observation in subjects[item]),
    )
    observations = subjects[subject]
    report = SavedTracking(
        status=TrackingStatus(
            id=asset.id,
            asset_id=asset.id,
            start_us=0,
            end_us=asset.duration_us,
            interval_us=request.interval_us,
            method="face",
            status="succeeded",
        ),
        subject_id=subject,
        observations=tuple(observations),
    )
    (destination / "face-observations.json").write_text(
        report.model_dump_json(indent=2)
    )
    print(
        f"Tracking {monotonic() - start:.2f}s · {len(observations)} observations "
        f"of {len(range(0, asset.duration_us, request.interval_us))} samples · "
        f"confidence {sum(item.confidence for item in observations) / len(observations):.3f}"
    )


async def prepare(source: Path, destination: Path, audio_demo: Path):
    tracking = SavedTracking.model_validate_json(
        (destination / "face-observations.json").read_bytes()
    )
    store = ProjectStore(destination / "projects")
    settings = ProjectSettings(
        resolution=Resolution(width=640, height=360),
        frame_rate=FrameRate(numerator=24, denominator=1),
    )
    projects = {}

    async def import_video(project, path):
        asset = await store.import_media(project.id, path.name, media_chunks(path))
        edit = store.edit_timeline(project.id, 0, AddClip(asset_id=asset.id))
        return asset, edit.timeline.tracks[0].clips[0]

    vertical = store.create("Camera · Tracked vertical short", settings)
    projects["vertical"] = str(vertical.id)
    asset, clip = await import_video(vertical, source)
    effect = tracking_effect(
        clip,
        asset,
        Resolution(width=360, height=640),
        tracking.status,
        tracking.observations,
        TrackingSettings(
            analysis_id=tracking.status.id,
            subject_id=tracking.subject_id,
            confidence=0.43,
            smoothing=0.62,
        ),
        zoom=1,
        safe_margin=0.1,
    )
    store.edit_timeline(
        vertical.id,
        1,
        lambda current: replace_camera(current, effect).model_copy(
            update={"output_aspect_ratio": "9:16"}
        ),
    )

    talking = store.create("Camera · Talking-head accents", settings)
    projects["talking-head"] = str(talking.id)
    _, clip = await import_video(talking, source)
    store.edit_timeline(
        talking.id,
        1,
        lambda current: replace_camera(
            current,
            movement(
                clip,
                "punch-in",
                intensity=0.43,
                start_us=900_000,
                duration_us=3_400_000,
            ),
        ),
    )

    product_input = destination / "synthetic-product.mp4"
    ffmpeg(
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=0x182135:s=640x360:r=24:d=6",
        "-vf",
        "drawbox=x=0:y=260:w=640:h=100:color=0x25344D:t=fill,"
        "drawbox=x=94:y=74:w=160:h=205:color=0x6B72BD:t=fill,"
        "drawbox=x=108:y=89:w=132:h=174:color=0x9798E7:t=fill,"
        "drawbox=x=322:y=138:w=205:h=140:color=0x4BBBA4:t=fill,"
        "drawbox=x=335:y=152:w=179:h=111:color=0x77E2C6:t=fill,"
        "drawtext=text=LUMEN:x=122:y=160:fontsize=29:fontcolor=0x20223A,"
        "drawtext=text=FIELD KIT:x=351:y=198:fontsize=30:fontcolor=0x153A3A",
        "-c:v",
        "libx264",
        "-threads",
        "1",
        "-pix_fmt",
        "yuv420p",
        product_input,
    )
    showcase = store.create("Camera · Synthetic product showcase", settings)
    projects["product"] = str(showcase.id)
    _, clip = await import_video(showcase, product_input)
    store.edit_timeline(
        showcase.id,
        1,
        lambda current: replace_camera(
            current, movement(clip, "ken-burns", intensity=0.65, duration_us=5_500_000)
        ),
    )
    store.edit_timeline(
        showcase.id,
        2,
        lambda current: add_motion(
            current,
            make_preset(
                "minimal_lower_third", 950_000, 3_150_000, text="LUMEN  /  FIELD KIT"
            ),
        ),
    )

    audio_id = (audio_demo / "project-id.txt").read_text().strip()
    origin = audio_demo / "projects" / audio_id
    shutil.copytree(origin, destination / "projects" / audio_id)
    identifier = UUID(audio_id)
    snapshot = store.project_snapshot(identifier)
    projects["combined"] = projects["baseline"] = audio_id
    original_picture = snapshot.project.timeline.tracks[0].clips[0].asset_id
    patterned = destination / "patterned-narration.mp4"
    ffmpeg(
        "-y",
        "-i",
        store.media_path(identifier, original_picture),
        "-vf",
        "drawgrid=w=32:h=32:t=1:c=0x364662,"
        "drawbox=x=59:y=91:w=56:h=178:c=0x516996:t=fill,"
        "drawbox=x=505:y=80:w=62:h=172:c=0x3C867A:t=fill",
        "-threads",
        "1",
        "-c:v",
        "libx264",
        "-c:a",
        "copy",
        patterned,
    )
    picture = await store.import_media(
        identifier, patterned.name, media_chunks(patterned)
    )

    def with_camera(project):
        timeline = project.timeline
        primary = timeline.tracks[0]
        clips = tuple(
            clip.model_copy(update={"asset_id": picture.id})
            if clip.asset_id == original_picture
            else clip
            for clip in primary.clips
        )
        timeline = timeline.model_copy(
            update={
                "tracks": (
                    primary.model_copy(update={"clips": clips}),
                    *timeline.tracks[1:],
                ),
                "text": tuple(
                    item.model_copy(update={"asset_id": picture.id})
                    if item.asset_id == original_picture
                    else item
                    for item in timeline.text
                ),
            }
        )
        for clip in clips:
            source = project.model_copy(update={"timeline": timeline})
            timeline = replace_camera(
                source,
                movement(clip, "slow-zoom", intensity=0.44, duration_us=2_400_000),
            )
        return timeline

    store.edit_timeline(identifier, snapshot.revision, with_camera)
    (destination / "projects.json").write_text(json.dumps(projects, indent=2) + "\n")


def render(destination: Path, variant: str):
    store = ProjectStore(destination / "projects")
    identifier = UUID(json.loads((destination / "projects.json").read_text())[variant])
    project = store.load(identifier)
    if variant == "baseline":
        project = project.model_copy(
            update={"timeline": project.timeline.model_copy(update={"camera": ()})}
        )
    output = destination / f"{variant}.mp4"
    source_hashes = {
        asset.id: hashlib.sha256(
            store.media_path(identifier, asset.id).read_bytes()
        ).hexdigest()
        for asset in project.assets
    }
    token = render_control.set(RenderControl("eco", Event()))
    start = monotonic()
    try:
        render_mp4(
            build_plan(project),
            lambda item: store.media_path(identifier, item),
            output,
            os.environ.get("REELIO_FFMPEG", "ffmpeg"),
        )
    finally:
        render_control.reset(token)
    assert all(
        hashlib.sha256(store.media_path(identifier, asset).read_bytes()).hexdigest()
        == digest
        for asset, digest in source_hashes.items()
    )
    print(f"{variant} · {monotonic() - start:.2f}s · {output} · source bytes unchanged")


def verify(destination: Path):
    for variant in CASES:
        path = destination / f"{variant}.mp4"
        result = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_name,codec_type,width,height,avg_frame_rate,start_time,duration,nb_frames",
                "-of",
                "json",
                str(path),
            ],
            text=True,
            timeout=15,
        )
        streams = json.loads(result)["streams"]
        video, audio = streams
        target = (360, 640) if variant == "vertical" else (640, 360)
        duration = (
            6
            if variant == "product"
            else 10
            if variant in ("combined", "baseline")
            else 8
        )
        assert (video["width"], video["height"]) == target
        assert video["codec_name"] == "h264" and audio["codec_name"] == "aac"
        assert video["avg_frame_rate"] == "24/1"
        assert int(video["nb_frames"]) == duration * 24
        assert (
            abs(float(video["duration"]) - duration) <= 0.04
            and abs(float(audio["duration"]) - duration) <= 0.04
        )
        assert abs(float(video["start_time"]) - float(audio["start_time"])) < 0.001
        ffmpeg("-xerror", "-i", path, "-map", "0:v", "-map", "0:a", "-f", "null", "-")
        print(
            f"{variant}: {target[0]}×{target[1]} at 24 fps; video {video['duration']}s, audio {audio['duration']}s; H.264/AAC"
        )
    digests = [
        hashlib.sha256(
            ffmpeg(
                "-i",
                destination / f"{variant}.mp4",
                "-map",
                "0:a:0",
                "-f",
                "s16le",
                "-",
                capture=True,
            ).stdout
        ).hexdigest()
        for variant in ("baseline", "combined")
    ]
    assert digests[0] == digests[1]
    print(f"Combined camera and baseline decoded audio SHA-256: {digests[0]}")
    video_hashes = [
        ffmpeg(
            "-i",
            destination / f"{variant}.mp4",
            "-map",
            "0:v:0",
            "-f",
            "hash",
            "-hash",
            "sha256",
            "-",
            capture=True,
        ).stdout
        for variant in ("baseline", "combined")
    ]
    assert video_hashes[0] != video_hashes[1]
    print("Combined camera and baseline decoded picture hashes differ.")
    for name, timecode in (
        ("vertical", "3"),
        ("talking-head", "2.5"),
        ("product", "2.5"),
        ("combined", "1.1"),
    ):
        ffmpeg(
            "-y",
            "-ss",
            timecode,
            "-i",
            destination / f"{name}.mp4",
            "-frames:v",
            "1",
            "-threads",
            "1",
            destination / f"{name}.webp",
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("track", "prepare", "verify", *CASES))
    parser.add_argument("--destination", type=Path, default=ARTIFACTS / "camera-demo")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--audio-demo", type=Path, default=ARTIFACTS / "audio-demo")
    args = parser.parse_args()
    output = args.destination.resolve()
    if args.action in ("track", "prepare") and args.source is None:
        parser.error("--source must point to an authorized local video excerpt")
    if args.action == "track":
        detect(args.source.resolve(), output)
    elif args.action == "prepare":
        asyncio.run(prepare(args.source.resolve(), output, args.audio_demo.resolve()))
    elif args.action == "verify":
        verify(output)
    else:
        render(output, args.action)


if __name__ == "__main__":
    main()

"""Reproduce Visual Engine demos from the authorized Phase 7 demo projects."""

import argparse
import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from threading import Event
from time import monotonic
from uuid import UUID

from reelio_core.camera_models import Region
from reelio_core.models import TextElement, TextStyle
from reelio_core.resources import heavy_work
from reelio_core.store import ProjectStore
from reelio_core.visual import color_preset
from reelio_core.visual_models import (
    ElementDepth,
    Grade,
    VisualEffect,
    VisualMask,
    VisualSettings,
)

from .control import RenderControl, render_control
from .ffmpeg import build_plan, render_mp4
from .segmentation import prepare_mask, sample_png

ROOT = Path(__file__).resolve().parents[2] / "artifacts"
VARIANTS = (
    "grade-before",
    "grade",
    "effects",
    "depth",
    "background",
    "product",
    "combined-before",
    "combined",
)


def from_camera(destination: Path, camera: Path, manual: bool) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    camera_ids = json.loads((camera / "projects.json").read_text())
    mapping = {}
    for name, case in (
        ("grade-before", "talking-head"),
        ("grade", "talking-head"),
        ("effects", "talking-head"),
        ("depth", "vertical"),
        ("background", "talking-head"),
        ("product", "product"),
        ("combined-before", "combined"),
        ("combined", "combined"),
    ):
        item = camera_ids[case]
        project_root = destination / name / "projects"
        shutil.copytree(camera / "projects" / item, project_root / item)
        store = ProjectStore(project_root)
        project_id = UUID(item)
        snapshot = store.project_snapshot(project_id)
        project = snapshot.project
        timeline = project.timeline
        clips = timeline.tracks[0].clips
        first = clips[0]
        clip_id = first.id
        props = {
            "clip_id": clip_id,
            "start_us": first.source_start_us,
            "end_us": first.source_end_us,
        }
        use_person = not manual and name in ("depth", "background")
        mask = VisualMask(
            clip_id=clip_id,
            kind="person" if use_person else "ellipse",
            region=Region(x=0.17, y=0.08, width=0.29, height=0.88),
            feather=0.035,
            expansion=0.012,
        )
        text = timeline.text
        visual = None
        if name == "grade":
            visual = VisualSettings(
                grades=(
                    Grade(clip_id=clip_id, controls=color_preset("cinematic", 0.86)),
                )
            )
        elif name == "effects":
            visual = VisualSettings(
                effects=tuple(
                    VisualEffect(**props, kind=kind, intensity=strength, layer=i)
                    for i, (kind, strength) in enumerate(
                        (("vignette", 0.65), ("film-grain", 0.37), ("letterbox", 0.30))
                    )
                )
            )
        elif name == "depth":
            mark = TextElement(
                text="ORBIT",
                start_us=650_000,
                end_us=7_300_000,
                style=TextStyle(
                    font_size=92, y=21, colour="#F2D09A", outline=0, shadow=0
                ),
            )
            text = (*text, mark)
            visual = VisualSettings(
                masks=(mask,), behind=(ElementDepth(kind="text", element_id=mark.id),)
            )
        elif name == "background":
            visual = VisualSettings(
                masks=(mask,),
                effects=(
                    VisualEffect(**props, kind="background-blur", intensity=0.85),
                ),
            )
        elif name == "product":
            visual = VisualSettings(
                grades=(
                    Grade(
                        clip_id=clip_id, controls=color_preset("clean-product", 0.85)
                    ),
                ),
                effects=(VisualEffect(**props, kind="glow", intensity=0.45),),
            )
        elif name == "combined":
            mark = TextElement(
                text="SIGNAL",
                start_us=2_000_000,
                end_us=4_500_000,
                style=TextStyle(
                    font_size=116, y=44, colour="#F2D09A", outline=1, shadow=0
                ),
            )
            text = (*text, mark)
            visual = VisualSettings(
                grades=(Grade(controls=color_preset("cool-documentary", 0.62)),),
                masks=(
                    mask.model_copy(
                        update={
                            "region": Region(x=0.16, y=0.15, width=0.26, height=0.6)
                        }
                    ),
                ),
                effects=(VisualEffect(**props, kind="vignette", intensity=0.40),),
                behind=(ElementDepth(kind="text", element_id=mark.id),),
            )
        elif name == "combined-before":
            # Keep the authored typography for a pure Visual Engine A/B.
            text = (
                *text,
                TextElement(
                    text="SIGNAL",
                    start_us=2_000_000,
                    end_us=4_500_000,
                    style=TextStyle(
                        font_size=116, y=44, colour="#F2D09A", outline=1, shadow=0
                    ),
                ),
            )
        if visual or text != timeline.text:
            store.edit_timeline(
                project_id,
                snapshot.revision,
                lambda _: timeline.model_copy(
                    update={"visual": visual, "text": text},
                ),
            )
        mapping[name] = item
    (destination / "projects.json").write_text(json.dumps(mapping, indent=2) + "\n")


def open_demo(destination, name):
    project_id = UUID(json.loads((destination / "projects.json").read_text())[name])
    store = ProjectStore(destination / name / "projects")
    return store, store.load(project_id)


def media_hashes(assets, resolve):
    digests = {}
    for asset in assets:
        with resolve(asset.id).open("rb") as source:
            digests[asset.id] = hashlib.file_digest(source, "sha256").hexdigest()
    return digests


def render(destination: Path, name: str) -> None:
    store, project = open_demo(destination, name)
    start = monotonic()
    token = render_control.set(RenderControl("eco", Event()))
    try:

        def resolve(asset_id):
            return store.media_path(project.id, asset_id)

        before = media_hashes(project.assets, resolve)
        with heavy_work:
            render_mp4(
                build_plan(project),
                resolve,
                destination / (name + ".mp4"),
                visual_dir=store.visual_directory(project.id),
            )
        after = media_hashes(project.assets, resolve)
        assert before == after
        print(f"{name}: {monotonic() - start:.2f}s; source media hashes unchanged")
    finally:
        render_control.reset(token)


def segment(destination: Path, name: str) -> None:
    store, project = open_demo(destination, name)
    clip = project.timeline.tracks[0].clips[0]
    asset = next(item for item in project.assets if item.id == clip.asset_id)
    mask = project.timeline.visual.masks[0]
    with heavy_work:
        token = render_control.set(RenderControl("eco", Event()))
        start = monotonic()
        try:
            generated = prepare_mask(
                mask,
                asset,
                store.media_path(project.id, asset.id),
                destination,
                store.visual_directory(project.id),
                clip.source_start_us,
                clip.source_end_us,
                "eco",
                "ffmpeg",
            )
            (destination / f"{name}-mask.png").write_bytes(sample_png(generated))
            print(
                f"{mask.kind}: {monotonic() - start:.3f}s; {generated.frames} samples; "
                f"{generated.misses} low confidence; cached={generated.cached}"
            )
        finally:
            render_control.reset(token)


def ffmpeg(*args, capture=False):
    return subprocess.run(
        ["ffmpeg", "-v", "error", *map(str, args)],
        check=True,
        capture_output=capture,
        timeout=30,
    ).stdout


def verify(destination: Path) -> None:
    audio = {}
    for key in VARIANTS:
        file = destination / f"{key}.mp4"
        probe = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_name,width,height,start_time,duration,avg_frame_rate,nb_frames",
                "-of",
                "json",
                str(file),
            ],
            timeout=20,
        )
        video, sound = json.loads(probe)["streams"]
        width, height = (360, 640) if key == "depth" else (640, 360)
        duration = 10 if key.startswith("combined") else 6 if key == "product" else 8
        assert video["codec_name"] == "h264" and sound["codec_name"] == "aac"
        assert (video["width"], video["height"]) == (width, height)
        assert (
            video["avg_frame_rate"] == "24/1"
            and int(video["nb_frames"]) == duration * 24
        )
        assert video["start_time"] == sound["start_time"] == "0.000000"
        assert abs(float(video["duration"]) - duration) < 0.001
        assert abs(float(sound["duration"]) - duration) < 0.001
        ffmpeg("-xerror", "-i", file, "-f", "null", "-")
        audio[key] = hashlib.sha256(
            ffmpeg("-i", file, "-map", "0:a:0", "-f", "s16le", "-", capture=True)
        ).hexdigest()
        still = "3.1" if key.startswith("combined") else "3"
        ffmpeg(
            "-y",
            "-ss",
            still,
            "-i",
            file,
            "-frames:v",
            "1",
            "-threads",
            "1",
            destination / f"{key}.webp",
        )
        print(
            f"{key}: {width}x{height}, {video['nb_frames']} frames at 24 fps, {duration}s, aligned A/V"
        )
    for before, after in (
        ("grade-before", "grade"),
        ("grade-before", "effects"),
        ("combined-before", "combined"),
    ):
        assert audio[before] == audio[after]
        pictures = [
            ffmpeg(
                "-i",
                destination / f"{name}.mp4",
                "-map",
                "0:v:0",
                "-f",
                "hash",
                "-hash",
                "sha256",
                "-",
                capture=True,
            )
            for name in (before, after)
        ]
        assert pictures[0] != pictures[1]
        print(f"{before}/{after}: decoded picture differs; decoded audio identical")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "verify", "segment", *VARIANTS))
    parser.add_argument("--destination", type=Path, default=ROOT / "visual-demo")
    parser.add_argument("--camera-demo", type=Path, default=ROOT / "camera-demo")
    parser.add_argument(
        "--manual",
        action="store_true",
        help="explicitly use geometric masks in the two person demos",
    )
    parser.add_argument("--case", choices=("depth", "background"), default="depth")
    args = parser.parse_args()
    destination = args.destination.resolve()
    if args.action == "prepare":
        from_camera(destination, args.camera_demo.resolve(), args.manual)
    elif args.action == "segment":
        segment(destination, args.case)
    elif args.action == "verify":
        verify(destination)
    else:
        render(destination, args.action)


if __name__ == "__main__":
    main()

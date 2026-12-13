import asyncio
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path
from time import monotonic

from reelio_core.cut import AddClip
from reelio_core.models import (
    FrameRate,
    ProjectSettings,
    Resolution,
    TextElement,
    TextStyle,
)
from reelio_core.motion import add_motion, add_transition, make_preset
from reelio_core.motion_models import MotionProperties, Transform, Transition
from reelio_core.store import ProjectStore
from reelio_core.typography import add_text
from reelio_core.visual import color_preset
from reelio_core.visual_models import Grade, VisualSettings
from reelio_render.ffmpeg import build_plan, render_mp4


def logo(path):
    def section(kind, data):
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data))
        )

    rows = bytearray()
    for y in range(128):
        rows.append(0)
        for x in range(128):
            diamond = abs(x - 63) + abs(y - 63)
            hue = (114, 230, 187, 255) if diamond < 59 else (0, 0, 0, 0)
            if diamond < 30:
                hue = (19, 29, 55, 255)
            if 53 <= x <= 73 and 47 <= y <= 80:
                hue = (255, 255, 255, 255)
            rows.extend(hue)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + section(b"IHDR", struct.pack(">IIBBBBB", 128, 128, 8, 6, 0, 0, 0))
        + section(b"IDAT", zlib.compress(rows))
        + section(b"IEND", b"")
    )


def main() -> None:
    destination = Path(__file__).resolve().parents[2] / "artifacts/motion-demo"
    destination.mkdir(parents=True, exist_ok=True)
    store = ProjectStore(destination / "projects")
    project = store.create(
        "Reelio Motion Demo",
        ProjectSettings(
            resolution=Resolution(width=640, height=360),
            frame_rate=FrameRate(numerator=24, denominator=1),
        ),
    )
    revision = 0

    async def ingest(path):
        async def data():
            yield path.read_bytes()

        return await store.import_media(project.id, path.name, data())

    def edit(action):
        nonlocal revision
        state = store.edit_timeline(project.id, revision, action)
        revision = state.revision
        return state

    with tempfile.TemporaryDirectory(prefix="reelio-motion-demo-") as folder:
        work = Path(folder)
        clips = []
        for name, colour, tone in (
            ("Indigo", "0x111B39", 330),
            ("Teal", "0x0B303A", 550),
        ):
            path = work / f"{name}.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=c={colour}:s=640x360:r=24:d=3",
                    "-f",
                    "lavfi",
                    "-i",
                    f"sine=frequency={tone}:sample_rate=48000:d=3",
                    "-c:v",
                    "mpeg4",
                    "-c:a",
                    "aac",
                    str(path),
                ],
                check=True,
                timeout=20,
            )
            clip = asyncio.run(ingest(path))
            state = edit(AddClip(asset_id=clip.id, source_end_us=3_000_000))
            clips.append(state.timeline.tracks[0].clips[-1])
        icon = work / "Reelio-mark.png"
        logo(icon)
        image = asyncio.run(ingest(icon))

    for name, start, end, transform, props in (
        (
            "editorial_chapter",
            300_000,
            2_200_000,
            Transform(x=50, y=46, width=79, height=29),
            MotionProperties(
                text="Form studies",
                font_family="DejaVu Serif",
                accent="#DFB984",
                subtitle="Frame-accurate graphics on the shared timeline",
                font_size=64,
            ),
        ),
        (
            "portrait_credit",
            2_100_000,
            5_800_000,
            Transform(x=7, y=76, width=49, height=17, anchor_x=0),
            MotionProperties(
                text="Field notes",
                font_family="DejaVu Serif",
                accent="#DFB984",
                subtitle="Structured presets and keyframes",
                font_size=42,
            ),
        ),
        (
            "animated_statistic",
            3_550_000,
            5_750_000,
            Transform(x=77, y=57, width=29, height=24),
            MotionProperties(text="Frames", to_value=144, font_size=66),
        ),
        (
            "logo_reveal",
            950_000,
            5_800_000,
            Transform(x=86, y=18, width=18, height=20),
            MotionProperties(image_asset_id=image.id),
        ),
    ):
        element = make_preset(
            name,
            start,
            end,
            transform=transform,
            properties=props,
            animation_duration_us=450_000,
            layer=2,
        )
        edit(lambda project, item=element: add_motion(project, item))
    edit(
        lambda project: add_transition(
            project,
            Transition(
                from_clip_id=clips[0].id,
                to_clip_id=clips[1].id,
                kind="iris",
                duration_us=800_000,
            ),
        )
    )
    edit(
        lambda project: add_text(
            project,
            TextElement(
                text="Picture transitions preserve source audio and caption timing.",
                start_us=3_350_000,
                end_us=5_700_000,
                style=TextStyle(font_size=34, y=95),
            ),
        )
    )
    edit(
        lambda project: project.timeline.model_copy(
            update={
                "visual": VisualSettings(
                    grades=(Grade(controls=color_preset("silver-print", 0.85)),)
                ),
            }
        )
    )
    snapshot = store.load(project.id)
    start = monotonic()
    video = destination / f"motion-demo-{str(project.id)[:8]}.mp4"
    render_mp4(
        build_plan(snapshot),
        lambda asset: store.media_path(project.id, asset),
        video,
        progress=lambda stage, percent: print(f"{percent:>3}% {stage}", flush=True),
    )
    print("Manifest:", destination / "projects" / str(project.id) / "project.json")
    print("Video:", video)
    print(f"Wall time: {monotonic() - start:.2f}s")
    subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_name,width,height,avg_frame_rate,duration",
            "-of",
            "json",
            str(video),
        ],
        check=True,
        timeout=8,
    )
    subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(video), "-f", "null", "-"],
        check=True,
        timeout=20,
    )


if __name__ == "__main__":
    main()

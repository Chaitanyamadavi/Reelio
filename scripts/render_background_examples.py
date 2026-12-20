"""Build the homepage loops with the editor's own FFmpeg compositor.

PYTHONPATH=backend backend/.venv/bin/python scripts/render_background_examples.py
"""

import subprocess
from datetime import UTC, datetime
from math import cos, pi, sin
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
from reelio_core.models import Clip, Project, Resolution, Timeline, Track
from reelio_core.probe import probe_media
from reelio_core.visual_models import BACKGROUND_PRESETS
from reelio_render.ffmpeg import build_plan, render_mp4

ASSETS = Path(__file__).resolve().parents[1] / "frontend/src/assets"


def scene(name, phase):
    def sky(top, bottom):
        return np.repeat(
            np.linspace(top, bottom, 360, dtype=np.uint8)[:, None, :], 640, axis=1
        )

    if name == "podcast-shorts":
        frame = sky((101, 34, 101), (243, 94, 56))
        for i in range(61):
            x = 20 + i * 10
            if abs(x - 320) < 64:
                continue
            a = 5 + int(66 * abs(sin(i * 0.7 + phase * 4) * cos(phase * 2 - i * 0.12)))
            cv2.line(frame, (x, 180 - a), (x, 180 + a), (255, 190, 133), 5, cv2.LINE_AA)
        for y in [130, 175]:
            cv2.circle(frame, (320, y), 26, (255, 244, 199), -1, cv2.LINE_AA)
        cv2.rectangle(frame, (294, 130), (346, 175), (255, 244, 199), -1)
        cv2.ellipse(
            frame, (320, 175), (42, 42), 0, 0, 180, (255, 244, 199), 7, cv2.LINE_AA
        )
        cv2.line(frame, (320, 217), (320, 244), (255, 244, 199), 8)
        cv2.line(frame, (294, 244), (346, 244), (255, 244, 199), 8)
    elif name == "anime-shorts":
        frame = sky((53, 49, 135), (255, 155, 121))
        cv2.circle(frame, (320, 151), 88, (255, 229, 181), -1, cv2.LINE_AA)
        for i, color in enumerate([(170, 83, 134), (114, 55, 112), (50, 30, 77)]):
            points = [
                (
                    x,
                    int(
                        201
                        + i * 43
                        + 30 * sin(x / 61 + i * 2)
                        + 8 * cos(x / 21)
                        + 4 * sin(x / 7)
                    ),
                )
                for x in range(641)
            ]
            cv2.fillPoly(frame, [np.array(points + [(640, 360), (0, 360)])], color)
        for x in (258, 382):
            cv2.line(frame, (x, 149), (x, 318), (55, 24, 59), 15)
        cv2.line(frame, (230, 186), (410, 186), (55, 24, 59), 10)
        cv2.polylines(
            frame,
            [np.array([(210, 128), (254, 140), (386, 140), (430, 128)])],
            False,
            (55, 24, 59),
            17,
            cv2.LINE_AA,
        )
        for i in range(87):
            x = int((i * 137 + 640 * phase / (2 * pi)) % 660) - 10
            y = (
                int((i * 61 + 380 * phase / (2 * pi) + 19 * sin(i + phase * 3)) % 380)
                - 10
            )
            cv2.ellipse(
                frame,
                (x, y),
                (2 + i % 6, 2),
                i * 37 + phase * 180 / pi,
                0,
                360,
                (255, 175, 202),
                -1,
                cv2.LINE_AA,
            )
    else:
        frame = sky((20, 17, 70), (221, 45, 129))
        cv2.circle(frame, (320, 157), 90, (255, 159, 74), -1, cv2.LINE_AA)
        for y in range(126, 200, 12):
            cv2.line(frame, (222, y), (418, y), (176, 39, 117), 1 + (y - 126) // 20)
        frame[200:] = (20, 12, 61)
        for x in range(-1200, 1900, 120):
            cv2.line(frame, (320, 200), (x, 360), (57, 174, 217), 1, cv2.LINE_AA)
        for i in range(13):
            y = 200 + int(160 * ((i + phase / pi) % 13 / 13) ** 3)
            cv2.line(frame, (0, y), (640, y), (87, 202, 255), 2, cv2.LINE_AA)
        for side in (-1, 1):
            cv2.line(
                frame,
                (320 + side * 24, 200),
                (320 + side * 254, 360),
                (255, 39, 153),
                6,
                cv2.LINE_AA,
            )
    return frame


def generate(name, target):
    with subprocess.Popen(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            "640x360",
            "-r",
            "24",
            "-i",
            "-",
            "-pix_fmt",
            "yuv420p",
            "-threads",
            "2",
            str(target),
        ],
        stdin=subprocess.PIPE,
    ) as proc:
        for frame in range(96):
            proc.stdin.write(scene(name, frame * 2 * pi / 96).tobytes())
    if proc.returncode:
        raise RuntimeError(name)


def main():
    directory = ASSETS / "backgrounds"
    directory.mkdir(exist_ok=True)
    for name, settings in BACKGROUND_PRESETS.items():
        with TemporaryDirectory() as folder:
            source = Path(folder) / "source.mp4"
            if name == "classic-blur":
                source = ASSETS / "clean-cut-before.mp4"
            elif name == "cinematic-blur":
                # Use the bright end of the Earth time-lapse above its baked-in subtitles.
                subprocess.run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-ss",
                        "1",
                        "-i",
                        str(ASSETS / "caption-studio.mp4"),
                        "-an",
                        "-vf",
                        "crop=496:278:72:0",
                        "-threads",
                        "2",
                        str(source),
                    ],
                    check=True,
                )
            else:
                generate(name, source)
            asset = probe_media(source, source.name, "ffprobe")
            clip = Clip(
                asset_id=asset.id,
                source_start_us=0,
                source_end_us=4_000_000,
                timeline_start_us=0,
            )
            timeline = Timeline(
                background=settings, tracks=[Track(name="Video", clips=[clip])]
            )
            now = datetime.now(UTC)
            project = Project(
                name=name,
                assets=[asset],
                timeline=timeline,
                created_at=now,
                updated_at=now,
            )
            plan = build_plan(project, resolution=Resolution(width=288, height=512))
            rendered = Path(folder) / "render.mp4"
            render_mp4(plan, {asset.id: source}.__getitem__, rendered)
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-y",
                    "-i",
                    str(rendered),
                    "-an",
                    "-c:v",
                    "copy",
                    "-movflags",
                    "+faststart",
                    str(directory / (name + ".mp4")),
                ],
                check=True,
            )


if __name__ == "__main__":
    main()

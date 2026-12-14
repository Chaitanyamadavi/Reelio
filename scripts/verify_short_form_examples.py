"""Check every built-in template's local video and poster without rendering again."""

import json
import subprocess
from pathlib import Path

from reelio_clipping.production import STYLES


def verify(directory: Path) -> dict:
    report = {}
    for key in STYLES:
        target = directory / f"{key}.mp4"
        poster = directory / f"{key}.webp"
        probe = json.loads(
            subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "stream=codec_type,codec_name,width,height,avg_frame_rate,nb_frames:format=duration",
                    "-of",
                    "json",
                    str(target),
                ]
            )
        )
        video, audio = probe["streams"]
        frames = int(video["nb_frames"])
        duration = float(probe["format"]["duration"])
        if (
            video["codec_name"] != "h264"
            or (video["width"], video["height"]) != (288, 512)
            or video["avg_frame_rate"] != "24/1"
            or audio["codec_name"] != "aac"
            or frames < 24
            or abs(duration - frames / 24) > 1 / 24
        ):
            raise ValueError(f"Unexpected demo format for {key}: {probe}")
        for path in (target, poster):
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-xerror",
                    "-threads",
                    "1",
                    "-i",
                    str(path),
                    "-f",
                    "null",
                    "-",
                ],
                check=True,
                timeout=60,
            )
        report[key] = {"seconds": round(duration, 3), "frames": frames}
    return report


if __name__ == "__main__":
    assets = Path(__file__).resolve().parents[1] / "frontend/src/assets"
    print(json.dumps(verify(assets), indent=2))

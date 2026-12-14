"""Assemble a comparison reel from the thirteen original local style examples."""

import argparse
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from reelio_clipping.production import STYLES

# Source-relative seconds select different sections of the shared Fold Lamp.
EXCERPTS = {
    "kinetic-caption-reel": 0,
    "creator-process-reel": 4,
    "rapid-product-reel": 7,
    "micro-story-reel": 0,
    "recap-montage": 8,
    "clean-podcast": 0,
    "dynamic-podcast": 2.75,
    "gaming-highlights": 6,
    "educational-short": 0,
    "interview-highlights": 2.75,
    "cinematic-story": 6.5,
    "minimal-talking-head": 7.8,
    "product-highlights": 9,
}
PACING = {
    "edges": "Trim the edges",
    "off": "Continuous shot",
    "pauses": "Trim pauses",
    "shots": "Cut on scene changes",
}


def label(text, x, y, size, colour="201E28", bold=False):
    font = "DejaVu Sans" + (r"\:style=Bold" if bold else "")
    return (
        f"drawtext=font='{font}':text='{text}':expansion=none:"
        f"x={x}:y={y}:fontsize={size}:fontcolor=0x{colour}"
    )


def render(output):
    assets = Path(__file__).resolve().parents[1] / "frontend/src/assets"
    args = ["ffmpeg", "-v", "error", "-xerror", "-nostdin", "-n"]
    parts = []
    count = len(EXCERPTS)
    for index, (key, start) in enumerate(EXCERPTS.items()):
        style = STYLES[key]
        captions = (
            style.captions.replace("_", " ").capitalize() + " captions"
            if style.captions
            else "No captions"
        )
        args.extend(
            ["-threads", "1", "-ss", str(start), "-i", str(assets / f"{key}.mp4")]
        )
        filters = [
            "trim=end_frame=72",
            "setpts=PTS-STARTPTS",
            "pad=960:540:632:14:color=0xFAF9FC",
            "drawbox=x=56:y=58:w=10:h=22:c=0x7255D9:t=fill",
            label("REELIO    /    SHORT FORM", 80, 61, 16, bold=True),
            label(f"{index + 1:02d}   /   {count:02d}", 56, 156, 19, "7255D9", True),
            label(style.name, 54, 196, 35, bold=True),
            label(captions, 56, 269, 23, "524D61"),
            label(PACING[style.cut], 56, 310, 23, "524D61"),
            label(
                f"{style.target_duration_us // 1_000_000} s target",
                56,
                351,
                23,
                "524D61",
            ),
            "drawbox=x=56:y=462:w=494:h=4:c=0xE5E0ED:t=fill",
            f"drawbox=x=56:y=462:w={round(494 * (index + 1) / count)}:h=4:c=0x7255D9:t=fill",
            label("FOLD LAMP     /     ORIGINAL STUDY", 56, 480, 13, "686079"),
        ]
        parts.append(f"[{index}:v]" + ",".join(filters) + f"[v{index}]")
        parts.append(
            f"[{index}:a]aresample=48000,atrim=end_sample=144000,asetpts=PTS-STARTPTS,"
            f"afade=t=in:d=0.04,afade=t=out:st=2.87:d=0.13[a{index}]"
        )
    inputs = "".join(f"[v{i}][a{i}]" for i in range(count))
    parts.append(f"{inputs}concat=n={count}:v=1:a=1[video][audio]")
    with TemporaryDirectory() as tmp:
        graph = Path(tmp) / "gallery.filters"
        graph.write_text(";".join(parts), encoding="utf-8")
        subprocess.run(
            [
                *args,
                "-filter_complex_threads",
                "1",
                "-filter_complex_script",
                str(graph),
                "-map",
                "[video]",
                "-map",
                "[audio]",
                "-c:v",
                "libx264",
                "-crf",
                "18",
                "-threads",
                "2",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
                str(output),
            ],
            check=True,
            timeout=180,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    render(parser.parse_args().output)

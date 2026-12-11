"""Measure the same browser fixture against the implementation on PYTHONPATH."""

import asyncio
import json
import sys
from pathlib import Path

from reelio_capture.browser import run_capture
from reelio_clipping.demo import probe
from reelio_core.capture import (
    CaptureRequest,
    Recording,
    Screenshot,
    Scroll,
    Target,
    Viewport,
    Wait,
)
from reelio_render.scene_demo import timed, website


def main():
    output = Path(sys.argv[1]).resolve()
    output.mkdir(exist_ok=True, parents=True)
    data = {}
    with website() as url:
        request = CaptureRequest(
            url=url,
            kind="record",
            viewport=Viewport(preset="custom", width=960, height=600),
            steps=(
                Screenshot(operation="screenshot", selector="#feature"),
                Recording(
                    operation="record",
                    duration_ms=3200,
                    actions=(
                        Target(operation="highlight", selector="#feature"),
                        Target(operation="click", selector="#toggle"),
                        Wait(operation="wait", ms=500),
                        Scroll(operation="scroll", pixels=240, ms=450),
                    ),
                ),
            ),
        )
        files, _ = timed(
            "screenshot_and_recording",
            lambda: asyncio.run(
                run_capture(request, output, "ffmpeg", lambda *_: None)
            ),
            data,
        )
    video = next(item for item in files if item.suffix == ".mp4")
    observed = next(
        item for item in probe(video)["streams"] if item["codec_type"] == "video"
    )
    assert (
        observed["width"] == 960
        and observed["height"] == 600
        and int(observed["nb_frames"]) == 48
    )
    data["output"] = {
        "width": 960,
        "height": 600,
        "frames": 48,
        "fps": observed["avg_frame_rate"],
    }
    (output / "benchmark.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()

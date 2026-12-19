import os
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic

from pydantic import BaseModel

from reelio_core.errors import EditConflict, InvalidEdit
from reelio_core.resources import heavy_work
from reelio_core.visual_models import ColorControls

from .control import Mode, RenderControl, render_control
from .errors import RenderFailed


class VisualAnalysis(BaseModel):
    samples: int
    exposure: float
    contrast: float
    luminance_percentiles: tuple[float, float, float]
    channel_means: tuple[float, float, float]
    shadow_clipping: float
    highlight_clipping: float
    suggested: ColorControls


def decode_frames(
    path,
    output,
    width,
    height,
    rate,
    start_us,
    count,
    deadline,
    ffmpeg,
    *,
    content=None,
):
    from .ffmpeg import _run, _seconds

    if control := render_control.get():
        control.check(output.parent)
        control.check_memory()
    fitted_width, fitted_height = content or (width, height)
    filters = f"fps={rate}:start_time=0:eof_action=pass,scale={fitted_width}:{fitted_height}:flags=area"
    if content:
        left, top = (width - fitted_width) // 2, (height - fitted_height) // 2
        filters += f",pad={width}:{height}:{left}:{top}:color=black"
    with path.open("rb") as source:
        _run(
            ffmpeg,
            [
                "-filter_threads",
                "1",
                "-threads",
                "1",
                "-ss",
                _seconds(start_us),
                "-protocol_whitelist",
                "fd",
                "-format_whitelist",
                "mov,matroska,ogg",
                "-i",
                "fd:",
                "-map",
                "0:V:0",
                "-an",
                "-vf",
                f"{filters},format=rgb24",
                "-frames:v",
                str(count),
                "-threads",
                "1",
                "-f",
                "rawvideo",
                str(output),
            ],
            deadline,
            source,
            watch=output.parent,
        )


def _percentile(histogram: list[int], count: int, percentile: float) -> float:
    threshold = max(1, round(count * percentile))
    total = 0
    for i, amount in enumerate(histogram):
        total += amount
        if total >= threshold:
            return i / 255
    return 1


def summarize(samples: Path, pixels_per_frame: int) -> VisualAnalysis:
    histogram = [0] * 256
    rgb = [0, 0, 0]
    frames = 0
    with samples.open("rb") as file:
        while data := file.read(pixels_per_frame * 3):
            if len(data) != pixels_per_frame * 3:
                break
            frames += 1
            for red, green, blue in zip(data[::3], data[1::3], data[2::3], strict=True):
                rgb[0] += red
                rgb[1] += green
                rgb[2] += blue
                histogram[(54 * red + 183 * green + 19 * blue) // 256] += 1
    if not frames:
        raise RenderFailed("No complete frames were available for visual analysis.")
    pixels = pixels_per_frame * frames
    low, mid, high = (
        _percentile(histogram, pixels, item) for item in (0.05, 0.5, 0.95)
    )
    red, green, blue = channels = tuple(total / pixels / 255 for total in rgb)
    whites = sum(histogram[252:]) / pixels
    blacks = sum(histogram[:4]) / pixels

    def restrained(value, limit):
        return round(min(limit, max(-limit, value)), 4)

    # Balance only small casts. Broadly coloured scenes provide weak evidence
    # of a white-balance error, and clips retain one fixed correction.
    neutral = max(channels) - min(channels) < 0.20
    suggested = ColorControls(
        brightness=restrained((0.44 - mid) * 0.45, 0.14),
        contrast=restrained((0.63 - high + low) * 0.4, 0.18),
        temperature=restrained((blue - red) * 0.45, 0.11) if neutral else 0,
        tint=restrained(((red + blue) / 2 - green) * 0.5, 0.10) if neutral else 0,
        highlights=-min(0.18, whites * 1.4),
        shadows=min(0.17, blacks * 1.1),
    )
    return VisualAnalysis(
        samples=frames,
        exposure=mid,
        contrast=high - low,
        luminance_percentiles=(low, mid, high),
        channel_means=channels,
        shadow_clipping=blacks,
        highlight_clipping=whites,
        suggested=suggested,
    )


@lru_cache(maxsize=64)
def _sample_visuals(
    path: Path, fingerprint: tuple[int, int], start_us: int, end_us: int, mode: Mode
) -> VisualAnalysis:
    return analyze_picture(path, start_us, end_us, mode, Event())


def analyze_picture(
    path: Path, start_us: int, end_us: int, mode: Mode, stop: Event
) -> VisualAnalysis:
    if not heavy_work.acquire(blocking=False):
        raise EditConflict(
            "Reelio is processing media. Retry when the current job finishes."
        )
    token = render_control.set(RenderControl(mode, stop))
    try:
        width, height = {
            "eco": (96, 54),
            "balanced": (144, 81),
            "performance": (192, 108),
        }[mode]
        with TemporaryDirectory(prefix="reelio-visual-") as directory:
            raw = Path(directory) / "samples.rgb"
            step = max(250_000, (end_us - start_us + 23) // 24)
            frames = (end_us - start_us + step - 1) // step
            decode_frames(
                path,
                raw,
                width,
                height,
                f"1000000/{step}",
                start_us,
                frames,
                monotonic() + 45,
                os.getenv("REELIO_FFMPEG", "ffmpeg"),
            )
            return summarize(raw, width * height)
    except RenderFailed as error:
        raise InvalidEdit(str(error)) from error
    finally:
        render_control.reset(token)
        heavy_work.release()


def sample_visuals(
    path: Path, start_us: int, end_us: int, mode: Mode
) -> VisualAnalysis:
    stats = path.stat()
    return _sample_visuals(
        path, (stats.st_size, stats.st_mtime_ns), start_us, end_us, mode
    )

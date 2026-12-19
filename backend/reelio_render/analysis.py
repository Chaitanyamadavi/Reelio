import math
from collections import Counter
from functools import lru_cache
from itertools import chain
from pathlib import Path
from statistics import median
from struct import Struct, unpack
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic

from pydantic import BaseModel

from reelio_core.errors import EditConflict, InvalidEdit
from reelio_core.resources import heavy_work

from .audio import FORMATS
from .control import RenderControl, render_control
from .errors import RenderFailed
from .ffmpeg import _run

RATE = 8_000
BLOCK_US = 20_000
PCM_BLOCK = Struct(f"<{RATE // 50}h")
BLOCK_SIZE = PCM_BLOCK.size
MAX_EVENTS = 10_000
MAX_DURATION_US = 7_200_000_000
WAVEFORM_BINS = 192


class Interval(BaseModel):
    start_us: int
    end_us: int


class AudioAnalysis(BaseModel):
    duration_us: int
    waveform: list[int]
    beats_us: list[int]
    peaks_us: list[int]
    transients_us: list[int]
    silence: list[Interval]
    activity: list[Interval]
    truncated: bool = False


def _intervals(windows: list[float], low: bool, duration: int) -> list[Interval]:
    runs = []
    start = None
    for index, level in enumerate(chain(windows, (1.0 if low else 0.0,))):
        matches = (level < (0.012 if low else 0.023)) == low
        if matches and start is None:
            start = index * BLOCK_US
        if not matches and start is not None:
            end = min(duration, index * BLOCK_US)
            if end - start >= (300_000 if low else 100_000):
                runs.append(Interval(start_us=start, end_us=end))
            start = None
    return runs


def _beats(transients: list[int]) -> list[int]:
    candidates = [
        right - left
        for left, right in zip(transients, transients[1:])
        if 250_000 <= right - left <= 1_000_000
    ]
    if len(candidates) < 3:
        return []
    bucket, votes = Counter(round(value / 40_000) for value in candidates).most_common(
        1
    )[0]
    if votes < 3:
        return []
    period = median(
        value for value in candidates if abs(value - bucket * 40_000) <= 45_000
    )
    result = set()
    for left, right in zip(transients, transients[1:]):
        if abs(right - left - period) <= 60_000:
            result.update((left, right))
    return sorted(result)


def analyze_pcm(path: Path) -> AudioAnalysis:
    count = path.stat().st_size // 2
    duration = count * 1_000_000 // RATE
    waveform = [0] * min(WAVEFORM_BINS, max(1, math.ceil(duration / BLOCK_US)))
    rms = []
    peaks, transients = [], []
    previous = 0.0
    with path.open("rb") as pcm:
        index = 0
        while chunk := pcm.read(BLOCK_SIZE):
            values = (
                PCM_BLOCK.unpack(chunk)
                if len(chunk) == BLOCK_SIZE
                else unpack(f"<{len(chunk) // 2}h", chunk)
            )
            peak = max(-min(values), max(values))
            level = (
                math.sqrt(sum(value * value for value in values) / len(values)) / 32768
            )
            rms.append(level)
            bucket = min(
                len(waveform) - 1, index * BLOCK_US * len(waveform) // max(1, duration)
            )
            waveform[bucket] = max(waveform[bucket], round(peak * 255 / 32768))
            t = index * BLOCK_US
            if peak >= 16_000 and (not peaks or t - peaks[-1] >= 150_000):
                peaks.append(t)
            if level > max(previous * 2.5, 0.020) and (
                not transients or t - transients[-1] >= 120_000
            ):
                transients.append(t)
            previous = 0.75 * previous + 0.25 * level
            index += 1
    silence = _intervals(rms, True, duration)
    activity = _intervals(rms, False, duration)
    beats = _beats(transients)
    return AudioAnalysis(
        duration_us=duration,
        waveform=waveform,
        silence=silence[:MAX_EVENTS],
        activity=activity[:MAX_EVENTS],
        transients_us=transients[:MAX_EVENTS],
        peaks_us=peaks[:MAX_EVENTS],
        beats_us=beats[:MAX_EVENTS],
        truncated=max(map(len, (silence, activity, transients, peaks, beats)))
        > MAX_EVENTS,
    )


@lru_cache(maxsize=24)
def analyze(path: Path, version: tuple[int, int], ffmpeg: str) -> AudioAnalysis:
    del version  # File identity forms part of the cache key.
    return analyze_audio(path, ffmpeg, Event())


def analyze_audio(path: Path, ffmpeg: str, stop: Event) -> AudioAnalysis:
    if not heavy_work.acquire(blocking=False):
        raise EditConflict(
            "Reelio is processing media. Try again when the current job finishes."
        )
    token = render_control.set(RenderControl("eco", stop))
    try:
        with (
            TemporaryDirectory(prefix="reelio-audio-analysis-") as directory,
            path.open("rb") as source,
        ):
            work = Path(directory)
            pcm = work / "analysis.pcm"
            current = render_control.get()
            current.check(work)
            current.check_memory()
            _run(
                ffmpeg,
                [
                    "-threads",
                    "1",
                    "-filter_threads",
                    "1",
                    "-protocol_whitelist",
                    "fd",
                    "-format_whitelist",
                    FORMATS,
                    "-i",
                    "fd:",
                    "-map",
                    "0:a:0",
                    "-vn",
                    "-sn",
                    "-dn",
                    "-ac",
                    "1",
                    "-ar",
                    str(RATE),
                    "-t",
                    "7200",
                    "-f",
                    "s16le",
                    str(pcm),
                ],
                monotonic() + 90,
                source,
                watch=work,
            )
            return analyze_pcm(pcm)
    except (RenderFailed, OSError) as error:
        raise InvalidEdit(f"Could not analyze audio: {error}") from error
    finally:
        render_control.reset(token)
        heavy_work.release()

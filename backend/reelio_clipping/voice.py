"""Compact, model-free vocal measurements from the clipping PCM pass."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from math import log2
from pathlib import Path
from statistics import median

from reelio_render.analysis import RATE

from .models import VoiceSample

VOICE_VERSION = 2
FRAME_MS = 40
FRAME = RATE * FRAME_MS // 1000


def voice_samples(
    path: Path, impacts: dict[int, float] | None = None
) -> dict[int, VoiceSample]:
    import numpy as np

    pcm = np.fromfile(path, dtype="<i2")
    window = np.hanning(FRAME)
    samples = {}
    # Bound temporary FFT arrays to one second even on long streams.
    for offset in range(0, len(pcm), RATE):
        block = pcm[offset : offset + RATE]
        frames = block[: len(block) // FRAME * FRAME].reshape(-1, FRAME).astype(float)
        if len(frames) < 3:
            continue
        frames -= frames.mean(axis=1, keepdims=True)
        power = (frames**2).mean(axis=1)
        audible = power > (32768 * 0.003) ** 2
        if audible.sum() < 3:
            continue
        frames = frames[audible]
        levels = 10 * np.log10(power[audible] / (32768**2))

        # Normalized autocorrelation at 75–500 Hz. Take the earliest strong
        # local maximum to avoid counting multiples of a period as low pitches.
        spectrum = np.fft.rfft(frames, n=2 * FRAME)
        corr = np.fft.irfft(abs(spectrum) ** 2)[:, : RATE // 75 + 2]
        energy = np.cumsum(frames**2, axis=1)
        lag = np.arange(RATE // 500 - 1, corr.shape[1])
        denom = energy[:, FRAME - 1 - lag] + energy[:, -1:] - energy[:, lag - 1]
        similarity = 2 * corr[:, lag] / np.maximum(denom, 1)
        middle = similarity[:, 1:-1]
        peaks = (middle > similarity[:, :-2]) & (middle >= similarity[:, 2:])
        strong = peaks & (
            middle >= np.maximum(0.55, 0.88 * middle.max(axis=1, keepdims=True))
        )
        pitch = RATE / lag[1:-1][strong.argmax(axis=1)]

        # Pure tones are also periodic. Require multiple spectral peaks in
        # the speech band, plus a changing spectral envelope across frames.
        bands = abs(np.fft.rfft(frames * window))[:, :160] ** 2
        local = bands[:, 1:-1]
        maxima = (local > bands[:, :-2]) & (local > bands[:, 2:])
        prominent = maxima & (local > 0.012 * local.max(axis=1, keepdims=True))
        voiced = strong.any(axis=1) & (prominent.sum(axis=1) >= 3)
        # Unpitched breath, laughter bursts and impacts can be missed by the
        # pitch tracker. Require a sustained, modulated broadband envelope.
        if impacts is not None and len(levels) >= 6 and voiced.mean() < 0.35:
            floor, peak = np.percentile(levels, [10, 90])
            broad = (prominent.sum(axis=1) >= 5).mean()
            if (
                peak > -30
                and peak - floor >= 8
                and broad > 0.4
                and (levels > peak - 10).sum() >= 5
            ):
                impacts[offset * 1_000_000 // RATE] = round(
                    float(min(1, (peak - floor) / 20) * broad), 3
                )
        count = int(voiced.sum())
        if count < 3:
            continue
        envelope = bands[voiced].reshape(count, 16, -1).sum(axis=2)
        envelope /= envelope.sum(axis=1, keepdims=True)
        change = np.abs(np.diff(envelope, axis=0)).sum(axis=1) / 2
        if np.median(change) < 0.055:
            continue

        low, mid, high = np.percentile(pitch[voiced], [15, 50, 85])
        quiet, level, loud = np.percentile(levels[voiced], [15, 50, 85])
        samples[offset * 1_000_000 // RATE] = VoiceSample(
            voiced_ms=count * FRAME_MS,
            level_db=round(float(level), 2),
            pitch_hz=round(float(mid), 1),
            pitch_span_st=round(float(12 * np.log2(high / low)), 2),
            modulation_db=round(float(loud - quiet), 2),
        )
    return samples


def _changes(signals, index):
    """Compare only voiced frames, excluding the event itself from the reference."""
    voice = signals[index].voice
    if not voice:
        return None
    nearby = [
        sample.voice
        for sample in signals[max(0, index - 45) : index + 46]
        if sample.voice and abs(sample.start_us - signals[index].start_us) > 3_000_000
    ]
    if len(nearby) < 2:
        # A lone vocalization may be the only voice for a long time. Require
        # substantial variation in *both* pitch and level within the sound.
        if (
            voice.pitch_span_st >= 4
            and voice.modulation_db >= 6
            and voice.voiced_ms >= 400
        ):
            return (None, voice.pitch_span_st)
        return None
    level = voice.level_db - median(other.level_db for other in nearby)
    shift = 12 * log2(voice.pitch_hz / median(other.pitch_hz for other in nearby))
    span_change = voice.pitch_span_st - median(other.pitch_span_st for other in nearby)
    # A sustained, modulated downward pitch change can be a groan even
    # without the abrupt increase in loudness typical of a shout.
    if (
        shift <= -4
        and voice.modulation_db >= 7
        and voice.voiced_ms >= 480
        and level >= -2
    ):
        return (level, shift)
    if level >= 5 and (abs(shift) >= 2 or span_change >= 2):
        return (level, shift)
    return None


@dataclass(frozen=True)
class Reaction:
    start_us: int
    end_us: int
    impact: float
    evidence: str


def reactions(source):
    """Group nearby emphatic seconds before choosing boundaries, across chunk seams."""
    signals = source.signals
    groups = []
    for index, signal in enumerate(signals):
        change = _changes(signals, index)
        if change:
            if not groups or signal.start_us - groups[-1][-1][0].end_us > 2_000_000:
                groups.append([])
            groups[-1].append((signal, *change))
    for group in groups:
        start, end = group[0][0].start_us, group[-1][0].end_us
        duration = sum(s.voice.voiced_ms for s, _, _ in group) / 1000
        timed = any(
            bisect_right(source.maximum_end, s.start_us)
            < bisect_left(source.starts, s.end_us)
            for s, _, _ in group
        )
        # Don't accumulate a few scattered voiced frames into a sustained event.
        if duration < max(0.32 if timed else 0.4, (end - start) / 1e6 * 0.12):
            continue
        levels = [db for _, db, _ in group if db is not None]
        span = median(s.voice.pitch_span_st for s, _, _ in group)
        strength = 0.48 + 0.16 * min(1, duration / 1.2) + 0.04 * timed
        if levels:
            gain = median(levels)
            shift = median(st for _, db, st in group if db is not None)
            contour = (
                f"pitch {shift:+.1f} semitones"
                if abs(shift) >= 2
                else f"{span:.1f} semitones of pitch variation"
            )
            evidence = f"{gain:+.1f} dB, {contour} vs nearby voice"
            strength += 0.19 * min(1, gain / 12) + 0.13 * min(
                1, max(abs(shift), span) / 5
            )
        else:
            modulation = median(s.voice.modulation_db for s, _, _ in group)
            evidence = f"{modulation:.1f} dB level range, {span:.1f} semitones of pitch variation"
            strength += 0.12 * min(1, span / 7)
        when = start // 1_000_000
        reason = f"Voice at {when // 60}:{when % 60:02d} · {duration:.2f} s voiced, {evidence}."
        if timed:
            reason += " Overlaps timed dialogue."
        yield Reaction(start, end, round(strength, 3), reason)

"""Fit and score complete Shorts using the final source window, before editing."""

from bisect import bisect_left, bisect_right
from uuid import uuid5

from .candidates import _unit, score

SECOND = 1_000_000


def indexed_events(source, settings, job, matches):
    """Supplement the scouting pass when a Phase 4 index is available."""
    for match in matches:
        frame = match.evidence
        if not (
            "return" in frame.events
            or frame.motion >= 0.24
            or ("cut" in frame.events and frame.saliency[2] >= 0.5)
            or ("?" in match.dialogue and frame.voiced_ms)
        ):
            continue
        item = score(
            source, match.start_us, match.end_us, settings, "gaming", job, event=True
        )
        yield item.model_copy(
            update={
                "moment_us": frame.start_us,
                "score": _unit(0.25 + 0.5 * match.score),
                "lower_confidence": match.score < 0.35,
                "components": {
                    **item.components,
                    "opening": item.components["visual"],
                    "action": frame.motion,
                    "payoff": _unit(max(frame.motion, frame.saliency[2])),
                },
                "explanations": (
                    f"Indexed {frame.shot} shot at {frame.start_us / SECOND:.1f} s · scene {frame.scene}.",
                ),
            }
        )


def _fit(source, item, cuts, window):
    """Prefer natural handles, allowing a shorter lead-in for a strong hook."""
    low = window.min_seconds * SECOND
    high = min(window.max_seconds * SECOND, source.asset.duration_us)
    if high < low:
        return None
    a, b = item.start_us, item.end_us
    anchor = item.moment_us if item.moment_us is not None else (a + b) // 2
    length = min(high, max(b - a, low + SECOND if b - a < low else low))
    center = max(0, min((a + b - length) // 2, source.asset.duration_us - length))
    # Try the event's original edges, a balanced lead-in and a nearby shot boundary.
    best = None
    first = bisect_left(cuts, center - 2 * SECOND)
    last = bisect_right(cuts, center + 2 * SECOND)
    for start in (center, a, b - length, anchor - length // 2, *cuts[first:last]):
        start = max(0, min(start, source.asset.duration_us - length))
        end = start + length
        i = bisect_right(source.maximum_end, start)
        j = bisect_left(source.starts, end)
        if i < j:
            start = min(start, source.starts[i])
            end = max(end, source.maximum_end[j - 1])
            # A nearby question and response are a single narrative unit.
            if (
                i
                and source.cues[i - 1].question
                and source.cues[i].pause_before_us < 2_500_000
            ):
                start = min(start, source.starts[i - 1])
            if (
                j < len(source.cues)
                and source.cues[j - 1].question
                and source.cues[j].pause_before_us < 2_500_000
            ):
                end = max(end, source.maximum_end[j])
            # Overlapping subtitle lines can straddle an expanded edge.
            while end - start <= high:
                prior = bisect_right(source.maximum_end, start)
                if start <= source.starts[prior]:
                    break
                start = source.starts[prior]
            while end - start <= high:
                stop = bisect_left(source.starts, end)
                if end >= source.maximum_end[stop - 1]:
                    break
                end = source.maximum_end[stop - 1]
        if not start <= anchor < end or end - start > high:
            continue
        if "thought" in item.components and (start > a + 250_000 or end < b - 450_000):
            continue
        coverage = (min(b, end) - max(a, start)) / (b - a)
        lead = abs(start - center) / SECOND
        bonus = float(start in cuts[first:last]) * 0.05
        if item.components.get("hook", 0) >= 0.7 and abs(start - a) < SECOND:
            bonus += 0.15
        value = (coverage + bonus - 0.02 * lead, start, end, anchor)
        if best is None or best < value:
            best = value
    return best[1:] if best else None


def fit_and_score(source, item, cuts, window, job, settings, mode):
    fit = _fit(source, item, cuts, window)
    if fit is None:
        return None
    start, end, anchor = fit
    measured = score(source, start, end, settings, "gaming", job, event=True)
    components = {**item.components, **measured.components}
    left = bisect_left(source.signal_starts, start)
    right = bisect_left(source.signal_starts, end)
    signals = source.signals[left:right]
    picture = [
        max(s.reveal, s.expression, 0 if s.cuts else min(1, 3 * s.visual))
        for s in signals
    ]
    opening = max(picture[:3], default=0)
    visual = _unit(sum(v >= 0.16 for v in picture) / max(3, len(picture) * 0.5))
    hook = max(
        opening,
        components["hook"] if measured.excerpt and mode != "visual_first" else 0,
    )
    components.update(opening=_unit(opening), hook=_unit(hook))
    context = (
        components["context"] if measured.excerpt and mode != "visual_first" else visual
    )
    strength = 0.65 * item.score + 0.15 * hook + 0.12 * context + 0.08 * visual
    if not (
        measured.excerpt
        or visual
        or sum(s.visual >= 0.045 and not s.cuts for s in signals) >= 3
        or "voice_impact" in components
        or "payoff" in components
    ):
        # An isolated sound effect has no standalone story.
        if sum(s.voice.voiced_ms for s in signals if s.voice) < 1500:
            return None
    return item.model_copy(
        update={
            "window": window,
            "id": uuid5(job, f"{source.asset.id}/{start}/{end}"),
            "start_us": start,
            "end_us": end,
            "moment_us": anchor,
            "score": _unit(strength),
            "components": components,
            "excerpt": measured.excerpt,
            "explanations": tuple(
                dict.fromkeys(
                    (
                        *item.explanations[:1],
                        *measured.explanations,
                        f"Opening hook {hook:.0%} · sustained visual activity {visual:.0%}.",
                    )
                )
            ),
        }
    )

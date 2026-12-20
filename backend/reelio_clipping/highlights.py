"""Rank local evidence across a full recording before limiting the saved pool."""

import re
from bisect import bisect_left, bisect_right
from itertools import accumulate, chain
from statistics import median
from uuid import uuid5

from reelio_core.errors import InvalidEdit

from .analysis import TOKEN
from .candidates import HOOK, MIN_DURATION, Source, _nearest, _unit, deduplicate, score
from .shorts import fit_and_score, indexed_events
from .voice import reactions

SECOND = 1_000_000
SHORTS_TARGET = 10
SHORTS_MINIMUM = 15 * SECOND
TURN = re.compile(
    r"\b(but then|turns out|until|instead|secret|finally|actually|suddenly|plot twist|except|punchline|realized|never expected)\b",
    re.I,
)


def _finished(item):
    return item.cue.text.rstrip().rstrip("\"’”'").endswith((".", "!", "?"))


def _dialogue(source, settings, job):
    cues = source.cues
    for i, first in enumerate(cues):
        opening = first.cue.start_us
        previous = source.maximum_end[i - 1] if i else 0
        if previous > opening:
            continue
        hook = HOOK.match(first.cue.text)
        if i and not (
            first.question
            or hook
            or first.pause_before_us >= 500_000
            or _finished(cues[i - 1])
        ):
            continue
        start = max(previous, opening - 250_000)
        # Stop at long pauses. Avoid ending on the question when a reply follows.
        ends = []
        for j in range(i, min(i + 80, len(cues))):
            last = cues[j]
            if j > i:
                # ASR sometimes joins a question to its answer using a comma.
                # A new hook after a finished thought is a better break than
                # stretching the clip to the nominal duration.
                prior = cues[j - 1]
                if last.pause_before_us > 2_500_000 or (
                    _finished(prior)
                    and not prior.question
                    and (
                        last.topic_boundary
                        or last.question
                        or HOOK.match(last.cue.text)
                    )
                    and ends
                ):
                    break
            finish = source.maximum_end[j]
            if finish - start > 40 * SECOND:
                break
            following = cues[j + 1] if j + 1 < len(cues) else None
            next_start = (
                following.cue.start_us if following else source.asset.duration_us
            )
            gap = next_start - finish
            if gap < 0 or (
                last.question and (first.question or following and gap < 2_500_000)
            ):
                continue
            end = min(next_start, finish + 450_000)
            if end - start < MIN_DURATION:
                if not _finished(last):
                    continue
                end = min(source.asset.duration_us, start + MIN_DURATION)
                if end - start < MIN_DURATION or end > next_start:
                    continue
            complete = _finished(last)
            if not complete and following and gap < 600_000:
                continue
            quality = (
                2 * complete
                + (gap >= 650_000)
                - abs(end - start - settings.duration_us) / settings.duration_us
            )
            ends.append((quality, end, complete))
        if not ends:
            continue
        _, end, complete = max(ends)
        item = score(source, start, end, settings, "interview", job)
        words = TOKEN.findall(item.excerpt.casefold())
        # A duplicated ASR sentence supplies no extra context.
        middle = len(words) // 2
        if words[:middle] == words[middle:]:
            continue
        if len(words) < 5 or len(set(words)) < 4 or (not complete and len(words) < 9):
            continue
        turn = TURN.search(item.excerpt)
        strong = bool(hook or first.question or turn or "!" in item.excerpt)
        if not strong and i and first.pause_before_us < 500_000:
            continue
        if first.question:
            reason = "Opens with a question"
        elif hook:
            reason = f"Opens with “{hook.group()}”"
        else:
            reason = (
                f"Builds to “{turn.group()}”"
                if turn
                else "Starts at a timed dialogue cue"
            )
        reason += (
            " and ends at sentence punctuation."
            if complete
            else " and ends at a cue boundary."
        )
        yield item.model_copy(
            update={
                "score": _unit(
                    (0.75 if strong else 0.32) * item.score
                    + 0.10 * bool(turn)
                    + 0.14 * complete
                    + 0.08 * bool(hook or first.question)
                    + 0.02 * first.topic_boundary
                    + 0.01 * (i == 0 or first.pause_before_us >= 500_000)
                ),
                "components": {**item.components, "thought": float(complete)},
                "lower_confidence": not strong,
                "moment_us": last_moment(source, end),
                "explanations": (reason, *item.explanations),
            }
        )


def last_moment(source, end):
    last = source.cues[bisect_left(source.starts, end) - 1].cue
    return (last.start_us + last.end_us) // 2


def _energy(signal):
    # A large frame difference can be just a cut. Require corroborating motion.
    motion = _motion(signal)
    sound = 0.65 * signal.activity + 0.35 * signal.audio
    return 1.25 * motion + 0.38 * sound + 0.25 * min(motion * 3, sound)


def _runs(values):
    # Merge brief dips in a buildup, including dips at a chunk seam.
    left = right = None
    for i, active in enumerate(values):
        if not active:
            continue
        if right is not None and i - right > 3:
            yield left, right + 1
            left = None
        if left is None:
            left = i
        right = i
    if left is not None:
        yield left, right + 1


def _motion(signal):
    return 0 if signal.cuts else min(signal.visual, 0.5)


def _visual_peaks(signals):
    # A soundtrack or a busy chapter can hide picture events in global energy.
    # Compare with the local background, excluding the immediate event.
    motion = [_motion(s) for s in signals]
    for i, value in enumerate(motion):
        if value < 0.10:
            yield False
            continue
        nearby = motion[max(0, i - 30) : max(0, i - 5)] + motion[i + 6 : i + 31]
        yield value >= (median(nearby) if nearby else 0) + 0.055


def _action(source, settings, job, *, visual_only=False):
    signals = source.signals
    if not signals:
        return
    energy = [_motion(s) if visual_only else _energy(s) for s in signals]
    floor = median(energy)
    threshold = max(0.085, floor + 0.055)
    if visual_only:
        active = list(_visual_peaks(signals))
    else:
        # A quiet answer can continue below the audio activity threshold.
        active = [
            value >= threshold
            or (
                not source.cues
                and signal.voice is not None
                and signal.voice.voiced_ms >= 240
            )
            for signal, value in zip(signals, energy, strict=True)
        ]
        if (
            floor >= 0.14
            and not source.cues
            and len(signals) <= 30
            and not any(sum(active[a:b]) >= 3 for a, b in _runs(active))
        ):
            # A short, continuously moving shot can be a single standalone clip.
            active = [value >= floor * 0.8 for value in energy]
    cuts = [s.start_us for s in signals if s.cuts]
    breaks = [(a + b) // 2 for a, b in source.silence if b - a <= 6 * SECOND]
    sums = list(accumulate(energy, initial=0))
    for left, right in _runs(active):
        # Choose a sustained core inside a long run, then include setup and release.
        # Keep room for handles within the action detector's 45-second core.
        # The final window can then expand to the requested runtime.
        width = min(right - left, settings.duration_us // SECOND, 35)
        if width < 2:
            continue
        anchor = max(
            range(left, right - width + 1), key=lambda i: sums[i + width] - sums[i]
        )
        stop = anchor + width
        support = sum(active[anchor:stop])
        if support < max(2, width * 0.5):
            continue
        core = signals[anchor:stop]
        moving = sum(s.visual >= 0.055 and not s.cuts for s in core)
        sounding = sum(s.activity >= 0.15 for s in core)
        # Without timed text, require sustained speech for audio-only passages.
        # A music bed, tone or an isolated sound effect cannot fill a slot.
        if moving < 2:
            voiced_ms = sum(s.voice.voiced_ms for s in core if s.voice)
            if visual_only or width < 4 or voiced_ms < 1500 or sounding < 2:
                continue
        a, b = core[0].start_us, core[-1].end_us
        low, high = (
            max(0, a - 5 * SECOND),
            min(source.asset.duration_us, b + 5 * SECOND),
        )
        start = max(0, a - 3 * SECOND)
        end = min(source.asset.duration_us, b + 3 * SECOND)
        for boundaries in (breaks, cuts):
            start = _nearest(boundaries, start, low, a - SECOND) or start
            end = _nearest(boundaries, end, b + SECOND, high) or end
        # A long, silent, still shoulder adds dead air instead of context.
        if max(energy[max(0, anchor - 3) : anchor], default=0) < 0.06:
            start = max(start, a - SECOND)
        if max(energy[stop : stop + 3], default=0) < 0.06:
            end = min(end, b + SECOND)
        # An audio-only run can start on the reply. Without text, include a
        # nearby voiced lead-in even if a short pause separated the phrases.
        if not source.cues and moving < 2:
            before = signals[max(0, anchor - 5) : anchor]
            onset = next((s.start_us for s in before if s.voice), None)
            if onset is not None:
                start = min(start, max(0, onset - 300_000))
        # A transition bin can hide the first beat of motion. Keep a short
        # lead-in even when snapping selected the cut immediately before it.
        if (
            anchor
            and signals[anchor - 1].cuts
            and start == signals[anchor - 1].start_us
        ):
            start = max(0, start - 500_000)
        # Never split a known line of dialogue at the edges of an action window.
        i, j = bisect_right(source.maximum_end, start), bisect_left(source.starts, end)
        if i < j:
            if moving < 2:
                # Let the transcript decide where speech alone should start and end.
                continue
            start = min(start, source.starts[i])
            end = max(end, source.maximum_end[j - 1])
        if not MIN_DURATION <= end - start <= 45 * SECOND:
            continue
        item = score(source, start, end, settings, "gaming", job, event=True)
        # Limit the influence of the single strongest sample and of cut counts.
        mean = (sum(energy[anchor:stop]) - max(energy[anchor:stop])) / (width - 1)
        sustained = min(1, support / 10)
        # Reward a rise through the passage, using thirds so one spike cannot
        # contribute a buildup bonus on a short transition.
        third = width // 3
        rise = (
            max(
                0,
                median(energy[stop - third : stop])
                - median(energy[anchor : anchor + third]),
            )
            if third >= 3
            else 0
        )
        strength = 0.3 * item.score + 0.4 * mean + 0.25 * sustained + 0.15 * rise
        components = dict(item.components)
        if moving >= 2:
            motion = [_motion(s) for s in core]
            opening = _unit(sum(motion[:2]) * 2.5)
            action = _unit(sum(motion) / 1.2)
            finish = max(motion[-max(2, third) :])
            release = _motion(signals[stop]) if stop < len(signals) else 0
            payoff = _unit(finish * 2 + max(0, finish - release) * 3)
            components.update(opening=opening, action=action, payoff=payoff)
            strength += 0.04 * opening + 0.12 * action + 0.06 * payoff
        weak = moving < 3 or (strength < 0.35 and not visual_only)
        if moving < 2:
            strength = min(0.33, strength)
        if width == 2:
            strength = min(0.32, strength)
        reason = []
        if moving:
            reason.append(f"motion in {moving} of {width} samples")
        if moving < 2:
            reason.append(f"{voiced_ms / 1000:.1f} s of speech-like audio")
        elif sounding:
            reason.append(f"active audio in {sounding} of {width} samples")
        detail = " and ".join(reason).capitalize()
        yield item.model_copy(
            update={
                "score": _unit(strength),
                "components": components,
                "moment_us": (a + b) // 2,
                "lower_confidence": weak,
                "explanations": (
                    f"{detail} (one-second windows).",
                    *(
                        (
                            f"Opening {opening:.0%} · Visible action {action:.0%} · Payoff {payoff:.0%} (late motion and release)",
                        )
                        if moving >= 2
                        else ()
                    ),
                    *item.explanations,
                ),
            }
        )


def _reaction_bounds(source, event, pauses):
    # Keep the preceding beat and the return to normal delivery. Favor a
    # nearby pause over a fixed cut, then protect any intersected speech.
    a, b = event.start_us, event.end_us
    start = _nearest(pauses, a - 6 * SECOND, a - 10 * SECOND, a - 4 * SECOND)
    end = _nearest(pauses, b + 5 * SECOND, b + 3 * SECOND, b + 9 * SECOND)
    if start is None:
        start = max(0, a - 6 * SECOND)
    if end is None:
        end = min(source.asset.duration_us, b + 5 * SECOND)
    i, j = bisect_right(source.maximum_end, start), bisect_left(source.starts, end)
    if i < j:
        start = min(start, source.starts[i])
        end = max(end, source.maximum_end[j - 1])
    return start, end


def reaction_candidates(source, settings, content, job, *, auto=False):
    if source.regions != [(0, source.asset.duration_us)]:
        raise InvalidEdit("Finish analyzing the full video before ranking Shorts.")
    pauses = sorted(
        point
        for a, b in source.silence
        for point in (a + min(450_000, (b - a) // 2), b - min(450_000, (b - a) // 2))
    )
    for event in reactions(source):
        start, end = _reaction_bounds(source, event, pauses)
        if end - start < MIN_DURATION:
            continue
        if end - start > 60 * SECOND:
            continue
        item = score(
            source, start, end, settings, "gaming", job, voice_impact=event.impact
        )
        # Match the vocal onset itself, not arbitrary motion during setup.
        # Two rising picture samples reject single-frame scene changes.
        bonus = 0
        evidence = event.evidence
        if auto:
            i = bisect_left(source.signal_starts, event.start_us)
            local = source.signals[max(0, i - 3) : i + 2]
            background = source.signals[max(0, i - 18) : max(0, i - 5)]
            floor = median(_motion(s) for s in background) if background else 0
            peaks = [_motion(s) - floor for s in local if _motion(s) >= floor + 0.08]
            if len(peaks) >= 2:
                bonus = 0.14 * min(1, sum(peaks) / 0.5)
                evidence = f"Motion peaks near the vocal reaction. {evidence}"
        yield item.model_copy(
            update={
                "score": _unit(event.impact + bonus),
                "moment_us": (event.start_us + event.end_us) // 2,
                "explanations": (
                    evidence,
                    f"{(event.start_us - start) / SECOND:.1f} s before the vocal change "
                    f"and {(end - event.end_us) / SECOND:.1f} s after it.",
                ),
            }
        )


def highlight_candidates(source: Source, settings, content, job):
    yield from reaction_candidates(source, settings, content, job, auto=True)
    yield from _dialogue(source, settings, job)
    yield from _action(source, settings, job)
    yield from _action(source, settings, job, visual_only=True)
    yield from _events(source, settings, job)


def _events(source, settings, job):
    signals = source.signals
    for picture in (True, False):
        values = [max(s.reveal, s.expression) if picture else s.impact for s in signals]
        for left, right in _runs(v >= 0.26 for v in values):
            if not picture and right - left > 4:
                continue
            # Split long action sequences at local peaks. A long bed of
            # background sound without an isolated onset supplies no event.
            for offset in range(left, right, 18):
                index = max(
                    range(offset, min(right, offset + 18)), key=values.__getitem__
                )
                signal = signals[index]
                local = (
                    values[max(0, index - 12) : index] + values[index + 1 : index + 13]
                )
                value = values[index]
                if local and value < median(local) + 0.15:
                    continue
                if not picture and (signal.voice or sum(v > 0.2 for v in local) > 3):
                    continue
                at = signal.start_us
                start = max(0, at - 4 * SECOND)
                end = min(source.asset.duration_us, signal.end_us + 3 * SECOND)
                if end - start < MIN_DURATION:
                    continue
                item = score(source, start, end, settings, "gaming", job, event=True)
                components = dict(item.components)
                if picture:
                    opening = max(
                        (s.reveal for s in signals[max(0, index - 3) : index + 1]),
                        default=0,
                    )
                    components.update(
                        opening=_unit(opening),
                        action=_unit(signal.expression),
                        payoff=_unit(value),
                    )
                    kind = (
                        "Held reveal"
                        if signal.reveal >= signal.expression
                        else "Localized subject change"
                    )
                    strength = 0.34 + 0.37 * value + 0.09 * opening
                else:
                    kind = "Modulated broadband burst"
                    strength = 0.27 + 0.30 * value
                yield item.model_copy(
                    update={
                        "score": _unit(strength),
                        "components": components,
                        "moment_us": at,
                        "lower_confidence": value < 0.45 or not picture,
                        "explanations": (
                            f"{kind} at {at / SECOND:.1f} s · {value:.0%} signal strength.",
                            *item.explanations,
                        ),
                    }
                )


def _context(source, item, job, cuts):
    """Extend around the event before comparing cuts. Never loop or pad."""
    duration = source.asset.duration_us
    a, b = item.start_us, item.end_us
    missing = max(0, SHORTS_MINIMUM - (b - a))
    # Leave a little trim room when there is real footage on both sides.
    if missing:
        length = min(duration, SHORTS_MINIMUM + SECOND)
        low, high = max(0, b - length), min(a, duration - length)
        center = min(high, max(low, (a + b - length) // 2))
        start = center
        if "payoff" in item.components:
            # A held reveal can lead into a sequence of action. When its
            # lead-in is still and has no dialogue, keep the reveal early.
            pivot = bisect_left(source.signal_starts, item.moment_us)
            before = source.signals[bisect_left(source.signal_starts, center) : pivot]
            after = source.signals[pivot : pivot + 5]
            if (
                not any(_motion(s) >= 0.055 or s.voice for s in before)
                and sum(_motion(s) >= 0.055 for s in after) >= 2
                and bisect_right(source.maximum_end, center)
                == bisect_left(source.starts, item.moment_us)
            ):
                center = high

            def context_value(left):
                i = bisect_left(source.signal_starts, left)
                j = bisect_left(source.signal_starts, left + length)
                return (
                    sum(
                        _motion(s)
                        for s in source.signals[i:j]
                        if a - 2 * SECOND <= s.start_us < b + 2 * SECOND
                    )
                    - 0.025 * abs(left - center) / SECOND
                )

            start = max(
                [center, *range(low, high + 1, SECOND), high], key=context_value
            )
        end = start + length
        for boundaries in (cuts, source.starts):
            point = _nearest(
                boundaries,
                start,
                max(0, start - 2 * SECOND),
                min(a, end - SHORTS_MINIMUM),
            )
            if point is not None:
                start = point
        for boundaries in (cuts, source.ends):
            point = _nearest(
                boundaries,
                end,
                max(b, start + SHORTS_MINIMUM),
                min(duration, end + 2 * SECOND),
            )
            if point is not None:
                end = point
    else:
        start, end = a, b
    # Extend to the edges of any overlapping transcript lines.
    i, j = bisect_right(source.maximum_end, start), bisect_left(source.starts, end)
    if i < j:
        start = min(start, source.starts[i])
        end = max(end, source.maximum_end[j - 1])
    if start < 0 or end > duration or not SHORTS_MINIMUM <= end - start <= 60 * SECOND:
        return None
    return item.model_copy(
        update={
            "id": uuid5(job, f"{source.asset.id}/{start}/{end}"),
            "start_us": start,
            "end_us": end,
            "excerpt": " ".join(c.cue.text for c in source.cues[i:j])[:480],
            "moment_us": item.moment_us if item.moment_us is not None else (a + b) // 2,
        }
    )


def _duplicate(item, words, old, previous):
    gap = max(item.start_us, old.start_us) - min(item.end_us, old.end_us)
    if item.id == old.id:
        return True
    anchored = item.moment_us is not None and old.moment_us is not None
    if gap < 0 and (
        item.window is not None
        or old.window is not None
        or not anchored
        or item.start_us <= old.moment_us < item.end_us
        or old.start_us <= item.moment_us < old.end_us
        or gap < -5 * SECOND
        or abs(item.moment_us - old.moment_us) < 11 * SECOND
    ):
        return True
    common = len(words & previous)
    size = min(len(words), len(previous))
    # Streamers often repeat a setup and sign-off around different reactions.
    both_reactions = (
        "voice_impact" in item.components and "voice_impact" in old.components
    )
    denominator = len(words | previous) if both_reactions else size
    if size >= 4 and common >= 0.8 * denominator:
        return True
    if anchored and abs(item.moment_us - old.moment_us) >= 11 * SECOND:
        return False
    # Nearby shoulders of one event can survive a strict overlap test.
    # Allow consecutive, independently worded questions with their own answers.
    later = item if item.start_us > old.start_us else old
    new_topic = (
        size >= 5 and common < 0.4 * size and later.components.get("hook", 0) >= 0.7
    )
    return not new_topic and (
        gap < 3 * SECOND or (gap < 8 * SECOND and size >= 4 and common >= 0.5 * size)
    )


def distinct_picks(ranked, limit=SHORTS_TARGET, *, duration_us=None):
    """Cover strong evidence and time regions first, then exhaust remaining options."""
    ranked = list(ranked)
    if not ranked:
        return []
    duration = duration_us or max(item.end_us for item in ranked)
    picks = []
    seen = []
    covered = set()

    def region(item):
        return (item.start_us + item.end_us) * limit // (2 * duration)

    def take(item):
        words = set(TOKEN.findall(item.excerpt.casefold()))
        if any(
            _duplicate(item, words, old, previous) for old, previous in zip(picks, seen)
        ):
            return False
        picks.append(item)
        seen.append(words)
        covered.add(region(item))
        return True

    # Start with the best overall moment. Give each strong kind of evidence
    # a chance even when the raw score scales differ (e.g. silent action).
    represented = set()
    stronger = set()
    for item in ranked:
        if item.lower_confidence:
            continue
        if len(picks) == limit or len(represented) == 3 or item.score < 0.35:
            break
        # A weaker alternate cut must not displace a stronger joint event.
        seconds = range(item.start_us // SECOND, (item.end_us + SECOND - 1) // SECOND)
        overlaps = not stronger.isdisjoint(seconds)
        stronger.update(seconds)
        if overlaps:
            continue
        if "voice_impact" in item.components:
            kind = "reaction"
        elif item.components.get("visual", 0) >= 0.08:
            kind = "picture"
        else:
            kind = "dialogue"
        if kind not in represented and take(item):
            represented.add(kind)
    for weak, spread in ((False, True), (False, False), (True, True), (True, False)):
        for item in ranked:
            if item.lower_confidence != weak:
                continue
            if len(picks) == limit:
                break
            if spread and region(item) in covered:
                continue
            take(item)
    if len(picks) < limit and len(picks) < len(ranked):
        # One long, high-scoring window may cover two standalone moments.
        # Try earliest finishes too, keeping the ranked choice on ties.
        best = picks
        picks, seen = [], []
        # Keep the complete setup and payoff of already selected reactions.
        # Their individual caption lines are not independent highlights.
        for item in best:
            if "voice_impact" in item.components:
                take(item)
        for item in sorted(ranked, key=lambda item: item.end_us):
            take(item)
            if len(picks) == limit:
                break
        if len(picks) <= len(best):
            picks = best
    return sorted(
        picks, key=lambda item: (item.lower_confidence, -item.score, item.start_us)
    )


def _without_replays(source, ranked):
    # Exact cut overlap is handled by distinct_picks. Compare a sequence of
    # moving frames to catch the same replay elsewhere, even after re-encoding.
    seen = {}
    for item in ranked:
        if item.excerpt or "voice_impact" in item.components:
            yield item
            continue
        first = bisect_left(source.signal_starts, item.start_us)
        last = bisect_left(source.signal_starts, item.end_us)
        hashes = [
            int(s.signature, 16)
            for s in source.signals[first:last]
            if s.signature and not s.cuts
        ]
        # A stable HUD can dominate the hash even as play changes underneath.
        if len(set(hashes)) < 4 or max((h ^ hashes[0]).bit_count() for h in hashes) < 8:
            yield item
            continue
        samples = [hashes[i * (len(hashes) - 1) // 4] for i in range(5)]
        bucket = seen.setdefault(samples[2] >> 56, [])
        if any(
            sum((a ^ b).bit_count() <= 3 for a, b in zip(samples, old)) >= 4
            for old in bucket
        ):
            continue
        bucket.append(samples)
        yield item


def _recover(source, settings, job, cuts, picks, ranked):
    motion = [_motion(s) for s in source.signals]
    for a, b in _runs(0.045 <= value for value in motion):
        peak = max(range(a, b), key=motion.__getitem__)
        at = source.signals[peak].start_us
        # A broad motion run already represented by a cut is not a
        # second highlight just because its peak is far from its midpoint.
        if any(
            p.start_us < source.signals[b - 1].end_us
            and source.signals[a].start_us < p.end_us
            for p in picks
        ):
            continue
        nearby = motion[max(0, a - 15) : a] + motion[b : b + 15]
        if not nearby or b - a > 22 or sum(v >= 0.045 for v in motion[a:b]) < 3:
            continue
        if median(motion[a:b]) < median(nearby) + 0.035:
            continue
        start = max(0, source.signals[a].start_us - SECOND)
        end = min(source.asset.duration_us, source.signals[b - 1].end_us + SECOND)
        item = score(source, start, end, settings, "gaming", job, event=True)
        cut = _context(
            source,
            item.model_copy(
                update={
                    "moment_us": at,
                    "score": _unit(0.2 + motion[peak] * 0.2),
                    "lower_confidence": True,
                    "explanations": (
                        "Sustained local motion in a quieter section.",
                        *item.explanations,
                    ),
                }
            ),
            job,
            cuts,
        )
        if cut:
            yield cut
    # Adjacent visual events can have overlapping shoulders. Try shorter,
    # asymmetric handles, keeping the event and never cutting a spoken line.
    for item in ranked:
        if "payoff" not in item.components or item.excerpt or item in picks:
            continue
        for lead in (5, 10):
            start = max(
                0,
                min(
                    item.moment_us - lead * SECOND,
                    source.asset.duration_us - SHORTS_MINIMUM,
                ),
            )
            end = start + SHORTS_MINIMUM
            if start < item.start_us - 3 * SECOND or end > item.end_us + 3 * SECOND:
                continue
            # Avoid turning the two shoulders of one event into two cuts.
            if any(abs(item.moment_us - p.moment_us) < 11 * SECOND for p in picks):
                continue
            if start == item.start_us and end == item.end_us:
                continue
            cut = _context(
                source,
                item.model_copy(
                    update={
                        "start_us": start,
                        "end_us": end,
                        "lower_confidence": True,
                    }
                ),
                job,
                cuts,
            )
            if cut:
                yield cut


def rank_shorts(
    source,
    settings,
    job,
    mode,
    target=SHORTS_TARGET,
    *,
    window=None,
    matches=(),
    rejected=(),
):
    generate = (
        reaction_candidates if mode == "voice_reactions" else highlight_candidates
    )
    if source.asset.duration_us < SHORTS_MINIMUM:
        return [], [], "Generate Shorts needs at least 15 seconds of source footage."
    cuts = [s.start_us for s in source.signals if s.cuts]

    def prepare(item):
        cut = (
            fit_and_score(source, item, cuts, window, job, settings, mode)
            if window
            else _context(source, item, job, cuts)
        )
        if cut and any(cut.start_us <= at < cut.end_us for at in rejected):
            return None
        return cut

    ranked = []
    supplemental = (
        indexed_events(source, settings, job, matches)
        if mode != "voice_reactions"
        else ()
    )
    for item in chain(generate(source, settings, None, job), supplemental):
        if mode == "dialogue":
            thought = item.components.get("thought")
            item = item.model_copy(
                update={
                    "score": _unit(
                        0.7 * item.score + 0.3 * thought
                        if thought is not None
                        else 0.24 * item.score
                    ),
                    "lower_confidence": item.lower_confidence or thought is None,
                }
            )
        if mode == "visual_first":
            c = item.components
            if "payoff" in c:
                # Deliberately independent of audio levels or soundtrack changes.
                strength = 0.20 * c["opening"] + 0.24 * c["action"] + 0.48 * c["payoff"]
                if item.lower_confidence:
                    strength *= 0.65
            else:
                strength = 0.18 * item.score
            item = item.model_copy(
                update={
                    "score": _unit(strength),
                    "lower_confidence": item.lower_confidence or "payoff" not in c,
                }
            )
        cut = prepare(item)
        if cut:
            ranked.append(cut)
    ranked.sort(
        key=lambda item: (
            item.lower_confidence,
            -item.score,
            item.start_us,
            item.end_us,
        )
    )
    ranked = list(_without_replays(source, ranked))
    picks = distinct_picks(ranked, limit=target, duration_us=source.asset.duration_us)
    if len(picks) < target and mode != "voice_reactions":
        # Revisit quieter regions using local contrast, including activity that
        # never reached the absolute threshold on the first pass.
        extra = list(_recover(source, settings, job, cuts, picks, ranked))
        if window:
            extra = [cut for item in extra if (cut := prepare(item))]
        if extra:
            ranked = list(
                _without_replays(
                    source, [*ranked, *sorted(extra, key=lambda c: -c.score)]
                )
            )
            picks = distinct_picks(
                ranked, limit=target, duration_us=source.asset.duration_us
            )
    pool = deduplicate(ranked, settings.limit, preferred=picks)
    reason = None
    if len(picks) < target:
        if mode == "voice_reactions":
            reason = (
                "No more distinct changes in vocal delivery supported a 15-second cut."
            )
        else:
            reason = "No more distinct 15-second cuts had clear picture, audio or dialogue evidence."
        if window:
            reason = f"No further distinct moments fit {window.min_seconds}–{window.max_seconds} seconds with sufficient evidence."
            if rejected:
                reason += " Rejected moments were excluded."
        if len(ranked) > len(picks):
            reason += " Overlapping cuts and repeat moments were skipped."
    return picks, pool, reason

"""Rank local evidence across a full recording before limiting the saved pool."""

from bisect import bisect_left, bisect_right
from itertools import accumulate
from statistics import median

from reelio_core.errors import InvalidEdit

from .analysis import TOKEN
from .candidates import HOOK, MIN_DURATION, Source, _nearest, _unit, deduplicate, score
from .voice import reactions

SECOND = 1_000_000
SHORTS_TARGET = 10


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
        if first.question:
            reason = "Opens with a question"
        elif hook:
            reason = f"Opens with “{hook.group()}”"
        else:
            reason = "Starts at a timed dialogue cue"
        reason += (
            " and ends at sentence punctuation."
            if complete
            else " and ends at a cue boundary."
        )
        yield item.model_copy(
            update={
                "score": _unit(
                    0.75 * item.score
                    + 0.14 * complete
                    + 0.08 * bool(hook or first.question)
                    + 0.02 * first.topic_boundary
                    + 0.01 * (i == 0 or first.pause_before_us >= 500_000)
                ),
                "explanations": (reason, *item.explanations),
            }
        )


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
    energy = [_energy(s) for s in signals]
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
        width = min(right - left, settings.duration_us // SECOND)
        if width < 3:
            continue
        anchor = max(
            range(left, right - width + 1), key=lambda i: sums[i + width] - sums[i]
        )
        stop = anchor + width
        support = sum(active[anchor:stop])
        if support < max(3, width * 0.5):
            continue
        core = signals[anchor:stop]
        moving = sum(s.visual >= 0.055 and not s.cuts for s in core)
        sounding = sum(s.activity >= 0.15 for s in core)
        # Without timed text, require sustained speech for audio-only passages.
        # A music bed, tone or an isolated sound effect cannot fill a slot.
        if moving < 3:
            voiced_ms = sum(s.voice.voiced_ms for s in core if s.voice)
            if visual_only or width < 4 or voiced_ms < 1500:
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
        if not source.cues and moving < 3:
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
            if moving < 3:
                # Let the transcript decide where speech alone should start and end.
                continue
            start = min(start, source.starts[i])
            end = max(end, source.maximum_end[j - 1])
        if not MIN_DURATION <= end - start <= 45 * SECOND:
            continue
        try:
            item = score(source, start, end, settings, "gaming", job)
        except InvalidEdit as error:
            if "too little" in str(error):
                continue
            raise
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
        if moving >= 3:
            motion = [_motion(s) for s in core]
            opening = _unit(sum(motion[:2]) * 2.5)
            action = _unit(sum(motion) / 1.2)
            finish = max(motion[-max(2, third) :])
            release = _motion(signals[stop]) if stop < len(signals) else 0
            payoff = _unit(finish * 2 + max(0, finish - release) * 3)
            components.update(opening=opening, action=action, payoff=payoff)
            strength += 0.04 * opening + 0.12 * action + 0.06 * payoff
        if strength < 0.20:
            continue
        reason = []
        if moving:
            reason.append(f"motion in {moving} of {width} samples")
        if moving < 3:
            reason.append(f"{voiced_ms / 1000:.1f} s of speech-like audio")
        elif sounding:
            reason.append(f"active audio in {sounding} of {width} samples")
        detail = " and ".join(reason).capitalize()
        yield item.model_copy(
            update={
                "score": _unit(strength),
                "components": components,
                "explanations": (
                    f"{detail} (one-second windows).",
                    *(
                        (
                            f"Opening {opening:.0%} · Visible action {action:.0%} · Payoff {payoff:.0%} (late motion and release)",
                        )
                        if moving >= 3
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
        if not MIN_DURATION <= end - start <= 60 * SECOND:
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


def _duplicate(item, words, old, previous):
    gap = max(item.start_us, old.start_us) - min(item.end_us, old.end_us)
    if gap < 0:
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
    for spread in (True, False):
        for item in ranked:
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
    return sorted(picks, key=lambda item: (-item.score, item.start_us))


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


def rank_shorts(source, settings, job, mode, target=SHORTS_TARGET):
    generate = (
        reaction_candidates if mode == "voice_reactions" else highlight_candidates
    )
    # Never truncate to the storage limit before considering late or less
    # represented events. Both passes operate on the same cached samples.
    ranked = sorted(
        generate(source, settings, None, job),
        key=lambda item: (-item.score, item.start_us, item.end_us),
    )
    ranked = list(_without_replays(source, ranked))
    picks = distinct_picks(ranked, limit=target, duration_us=source.asset.duration_us)
    pool = deduplicate(ranked, settings.limit, preferred=picks)
    reason = None
    if len(picks) < target:
        if mode == "voice_reactions":
            reason = "No other distinct changes in vocal delivery had enough setup and follow-through."
        else:
            reason = "No other distinct moments had sustained action, a clear voice reaction or enough dialogue to stand alone."
        if len(ranked) > len(picks):
            reason += " Overlapping cuts and repeat moments were skipped."
    return picks, pool, reason

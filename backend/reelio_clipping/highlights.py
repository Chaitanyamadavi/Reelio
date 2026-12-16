"""Local Shorts baseline. Keep the ranked pool independent of production."""

from bisect import bisect_left, bisect_right
from itertools import accumulate
from statistics import median

from reelio_core.errors import InvalidEdit

from .analysis import TOKEN
from .candidates import HOOK, MIN_DURATION, Source, _nearest, _unit, overlap, score
from .voice import reactions

SECOND = 1_000_000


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
            if gap < 0 or (last.question and following and gap < 2_500_000):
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
        if len(words) < 5 or len(set(words)) < 4:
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
    motion = 0 if signal.cuts else min(signal.visual, 0.5)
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


def _action(source, settings, job):
    signals = source.signals
    if not signals:
        return
    energy = [_energy(s) for s in signals]
    floor = median(energy)
    threshold = max(0.085, floor + 0.055)
    active = [value >= threshold for value in energy]
    if sum(active) < 3 and floor >= 0.14 and not source.cues:
        # A consistently busy recording may have no distinct peak above its median.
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
        if max(moving, sounding) < 3:
            continue
        # A brief audio-only effect need not fill a slot in a mixed recording.
        if moving < 3 and sounding < 6 and not any(s.voice for s in core):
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
        # Never split a known line of dialogue at the edges of an action window.
        i, j = bisect_right(source.maximum_end, start), bisect_left(source.starts, end)
        if i < j:
            if moving < 3:
                # Let the transcript decide where speech alone should start and end.
                continue
            start = min(start, source.starts[i])
            end = max(end, source.maximum_end[j - 1])
        if end - start > 45 * SECOND:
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
        reason = []
        if moving:
            reason.append(f"motion in {moving} of {width} samples")
        if sounding:
            reason.append(f"active audio in {sounding} of {width} samples")
        detail = " and ".join(reason).capitalize()
        yield item.model_copy(
            update={
                "score": _unit(strength),
                "explanations": (
                    f"{detail} (1 sample/sec).",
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


def reaction_candidates(source, settings, content, job):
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
        yield item.model_copy(
            update={
                "score": event.impact,
                "explanations": (
                    event.evidence,
                    f"{(event.start_us - start) / SECOND:.1f} s before the vocal change "
                    f"and {(end - event.end_us) / SECOND:.1f} s after it.",
                ),
            }
        )


def highlight_candidates(source: Source, settings, content, job):
    yield from reaction_candidates(source, settings, content, job)
    yield from _dialogue(source, settings, job)
    yield from _action(source, settings, job)


def distinct_picks(ranked, limit=3):
    """Apply posting constraints after ranking, including after a future rerank."""
    picks = []
    seen = []
    for item in ranked:
        if any(overlap(item, old) > 0 for old in picks):
            continue
        words = set(TOKEN.findall(item.excerpt.casefold()))
        if any(
            min(len(words), len(old)) >= 4
            and len(words & old) >= 0.8 * min(len(words), len(old))
            for old in seen
        ):
            continue
        picks.append(item)
        seen.append(words)
        if len(picks) == limit:
            break
    return picks

import json
import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from itertools import accumulate
from uuid import UUID, uuid5

from reelio_core.errors import ExportNotFound, InvalidEdit
from reelio_core.models import MediaAsset

from .analysis import SIGNALS, TOKEN
from .models import (
    BoundaryEdit,
    Candidate,
    CandidateRequest,
    Candidates,
    ChatInput,
    NewCandidate,
    RankRequest,
    Scores,
    Segment,
    Selection,
    Signal,
)

PRESETS = {
    "podcast": (2.0, 1.1, 2.0, 1.4, 1.1, 0.25, 2.0, 1.0, 0.35),
    "interview": (1.8, 1.2, 2.4, 1.1, 0.8, 0.4, 2.0, 1.0, 0.25),
    "gaming": (0.5, 0.35, 0.75, 0.45, 2.0, 2.7, 1.3, 1.1, 1.6),
    "education": (1.3, 1.55, 2.5, 1.2, 0.55, 0.75, 2.3, 1.0, 0.25),
    "product": (1.65, 1.2, 1.7, 1.0, 0.65, 1.6, 2.25, 1.1, 0.2),
}
FEATURES: tuple[Scores, ...] = (
    "hook",
    "clarity",
    "context",
    "density",
    "audio",
    "visual",
    "topic",
    "duration",
    "chat",
)
HOOK = re.compile(
    r"^(how|why|what|when|here|never|imagine|the first|the biggest|the best|this is)\b",
    re.IGNORECASE,
)
MIN_DURATION = 3_000_000
MAX_DURATION = 180_000_000


def _unit(value):
    return round(max(0.0, min(1.0, value)), 3)


@dataclass
class Source:
    asset: MediaAsset
    cues: list[Segment] = field(default_factory=list)
    signals: list[Signal] = field(default_factory=list)
    chat: list[tuple[int, int]] = field(default_factory=list)
    silence: list[tuple[int, int]] = field(default_factory=list)
    regions: list[tuple[int, int]] = field(default_factory=list)

    def __post_init__(self):
        self.starts = [item.cue.start_us for item in self.cues]
        self.maximum_end = list(
            accumulate((item.cue.end_us for item in self.cues), max)
        )
        self.ends = sorted({item.cue.end_us for item in self.cues})
        self.signal_starts = [item.start_us for item in self.signals]
        self.chat_starts = [time for time, _ in self.chat]
        self.median_chat = max(
            1.0, sum(count for _, count in self.chat) / max(1, len(self.chat))
        )


def source_data(repo, job, asset) -> Source:
    with repo.connect() as db:
        rows = db.execute(
            "SELECT start,end,signals,silence FROM chunk WHERE job=? AND asset=? ORDER BY start",
            (str(job), str(asset.id)),
        ).fetchall()
        cues = db.execute(
            "SELECT cue FROM transcript WHERE job=? AND asset=? ORDER BY start,end",
            (str(job), str(asset.id)),
        ).fetchall()
    chat = repo.input(asset.id, "chat", job)
    regions = []
    for start, end, _, _ in rows:
        if regions and regions[-1][1] == start:
            regions[-1] = regions[-1][0], end
        else:
            regions.append((start, end))
    return Source(
        asset=asset,
        regions=regions,
        silence=[tuple(pair) for row in rows for pair in json.loads(row["silence"])],
        cues=[Segment.model_validate_json(row[0]) for row in cues],
        signals=[
            signal for row in rows for signal in SIGNALS.validate_json(row["signals"])
        ],
        chat=sorted(
            (event.time_us, event.count)
            for event in ChatInput.model_validate_json(chat).events
        )
        if chat
        else [],
    )


def overlap(a, b):
    return max(0, min(a.end_us, b.end_us) - max(a.start_us, b.start_us)) / min(
        a.end_us - a.start_us, b.end_us - b.start_us
    )


def _scoring_transcript(cues, start, end):
    snippets = []
    timed = 0
    for item in cues:
        cue = item.cue
        if start <= cue.start_us and cue.end_us <= end:
            snippets.append(cue.text)
            timed += len(cue.words)
        elif cue.words:
            words = [
                word.text
                for word in cue.words
                if start <= word.start_us and word.end_us <= end
            ]
            snippets.extend(words)
            timed += len(words)
    return " ".join(snippets), timed


def score(
    source: Source,
    start: int,
    end: int,
    settings: CandidateRequest,
    content,
    job: UUID,
    identifier=None,
    origin="heuristic",
    *,
    voice_impact: float = 0,
    event: bool = False,
):
    duration = end - start
    seconds = duration / 1e6
    if (
        not 0 <= start < end <= source.asset.duration_us
        or not MIN_DURATION <= duration <= MAX_DURATION
    ):
        raise InvalidEdit("Choose a 3–180 second range within the recording.")
    first = bisect_right(source.maximum_end, start)
    last = bisect_left(source.starts, end)
    cues = [item for item in source.cues[first:last] if item.cue.end_us > start]
    begin = max(0, bisect_right(source.signal_starts, start) - 1)
    finish = bisect_left(source.signal_starts, end)
    signals = [item for item in source.signals[begin:finish] if item.end_us > start]

    def weight(signal):
        return max(0, min(end, signal.end_us) - max(start, signal.start_us)) / duration

    activities = sum(item.activity * weight(item) for item in signals)
    peaks = sum(item.peaks for item in signals)
    transients = sum(item.transients for item in signals)
    cuts = sum(item.cuts for item in signals)
    loudness = sum(item.audio * weight(item) for item in signals)
    movement = sum(item.visual * weight(item) for item in signals)
    if (
        not cues
        and not event
        and not voice_impact
        and activities < 0.07
        and loudness < 0.05
        and movement < 0.08
        and not cuts
    ):
        raise InvalidEdit("This range has too little speech, sound or visual activity.")
    text, timed = _scoring_transcript(cues, start, end)
    words = TOKEN.findall(text)
    complete_start = bool(cues and 0 <= cues[0].cue.start_us - start < 2_000_000)
    complete_end = bool(
        cues
        and 0 <= end - cues[-1].cue.end_us < 3_000_000
        and cues[-1].cue.text.rstrip("\"’”'")[-1:] in ".!?"
    )
    question = bool(complete_start and cues[0].question and cues[0].cue.end_us <= end)
    hook = bool(complete_start and HOOK.match(text))
    answer = any(
        start <= prompt.cue.start_us
        and prompt.cue.end_us <= end
        and prompt.question
        and reply.answer_likely
        and reply.cue.end_us <= end
        for prompt, reply in zip(cues, cues[1:])
    )
    topics = [topic for topic in settings.topics if topic.casefold() in text.casefold()]
    fillers = sum(
        start <= timestamp < end for item in cues for timestamp in item.fillers
    )
    chat = sum(
        count
        for _, count in source.chat[
            bisect_left(source.chat_starts, start) : bisect_left(
                source.chat_starts, end
            )
        ]
    )
    components = {
        "hook": _unit(
            0.85 if question else (0.72 if hook else (0.35 if text else 0.1))
        ),
        "clarity": _unit(
            0.40 + 0.55 * timed / max(1, len(words)) - fillers / max(1, len(words))
        )
        if text
        else 0,
        "context": _unit(
            0.32 * complete_start
            + 0.38 * complete_end
            + 0.24 * answer
            + 0.06 * bool(text)
        ),
        "density": _unit(len(words) / max(1.0, seconds * 2.65)),
        "audio": _unit(
            0.45 * activities
            + 0.38 * loudness
            + 0.17 * min(1.0, (peaks + transients) / max(1.0, seconds * 1.5))
        ),
        "visual": _unit(movement * 0.82 + min(0.45, cuts * 0.15)),
        "topic": _unit(len(topics) / min(3, max(1, len(settings.topics)))),
        "duration": _unit(
            1 - abs(duration - settings.duration_us) / settings.duration_us
        ),
        "chat": _unit(chat / max(1.0, source.median_chat * seconds * 0.75)),
    }
    weights = dict(zip(FEATURES, PRESETS[content], strict=True)) | settings.weights
    if not settings.topics:
        weights["topic"] = 0
    if not source.chat:
        weights["chat"] = 0
    if source.asset.kind == "audio":
        weights["visual"] = 0
    if not source.asset.has_audio:
        weights["audio"] = 0
    if not source.cues:
        for key in ("hook", "clarity", "context", "density"):
            weights[key] = 0
    total = sum(weights.values())
    if not total:
        raise InvalidEdit(
            "Set a positive weight for at least one available scoring component."
        )
    reasons = []
    if question:
        reasons.append("Opens with a transcript question.")
    elif hook:
        reasons.append("Opening matches a hook pattern.")
    if answer:
        reasons.append("Contains a likely question-and-answer exchange.")
    if complete_start and complete_end:
        reasons.append("Boundaries follow complete transcript cues.")
    if topics:
        reasons.append("Matches topics " + ", ".join(topics[:3]) + ".")
    if cuts:
        reasons.append(f"Sampled scene-change events: {cuts}.")
    elif movement > 0.05:
        reasons.append("Sampled picture motion contributes to this score.")
    if peaks or transients:
        reasons.append(f"Audio events: {peaks} peaks and {transients} transients.")
    if chat:
        reasons.append(f"Imported chat activity: {chat} events in this range.")
    if not reasons:
        reasons.append(
            "Ranked from available activity, transcript and duration signals."
        )
    if voice_impact:
        components["voice_impact"] = _unit(voice_impact)
    return Candidate(
        id=identifier or uuid5(job, f"{source.asset.id}/{start}/{end}"),
        asset_id=source.asset.id,
        start_us=start,
        end_us=end,
        score=_unit(sum(components[key] * weights[key] for key in FEATURES) / total),
        components=components,
        explanations=tuple(reasons),
        excerpt=text[:480],
        origin=origin,
    )


def _nearest(values, target, low, high):
    left, right = bisect_left(values, low), bisect_right(values, high)
    index = bisect_left(values, target, lo=left, hi=right)
    return min(
        values[max(left, index - 1) : min(right, index + 1)],
        key=lambda value: (abs(value - target), value),
        default=None,
    )


def _anchors(source, settings):
    target = settings.duration_us
    anchors = set()
    for region_start, region_end in source.regions:
        step = max(4_000_000, target // 2)
        for point in range(region_start, region_end, step):
            snapped = _nearest(
                source.starts,
                point,
                max(region_start, point - step // 3),
                point + step // 3,
            )
            anchors.add(snapped if snapped is not None else point)
    for index, cue in enumerate(source.cues):
        if (
            cue.question
            or cue.topic_boundary
            or cue.pause_before_us > 750_000
            or HOOK.match(cue.cue.text)
            or index % 5 == 0
        ):
            anchors.add(cue.cue.start_us)
    for event in sorted(
        source.signals,
        key=lambda item: (
            item.audio + item.visual + min(0.5, item.transients / 10) + item.cuts,
            -item.start_us,
        ),
        reverse=True,
    )[:75]:
        if event.audio + event.visual > 0.12 or event.cuts:
            anchors.add(max(0, event.start_us - target // 4))
    for tick, _count in sorted(source.chat, key=lambda item: (-item[1], item[0]))[:25]:
        anchors.add(max(0, tick - target // 4))
    for mark in settings.marks:
        if mark.asset_id == source.asset.id:
            if mark.time_us >= source.asset.duration_us:
                raise InvalidEdit("A marked timestamp is outside its recording.")
            anchors.add(max(0, mark.time_us - target // 3))
    return sorted(anchors)


def generate(source, settings, content, job):
    target = settings.duration_us
    allowance = min(6_000_000, target // 4)
    limits = [item[0] for item in source.regions]
    for start in _anchors(source, settings):
        region = bisect_right(limits, start) - 1
        if region < 0:
            continue
        _, upper = source.regions[region]
        expected = min(upper, start + target)
        if expected - start < max(MIN_DURATION, target // 2):
            continue
        boundary = _nearest(
            source.ends,
            expected,
            max(start + MIN_DURATION, expected - allowance),
            min(upper, expected + allowance, start + MAX_DURATION),
        )
        end = boundary if boundary is not None else expected
        try:
            yield score(source, start, end, settings, content, job)
        except InvalidEdit as error:
            if "too little" not in str(error):
                raise


def deduplicate(items, limit, *, preferred=()):
    chosen = list(preferred)
    for item in sorted(
        items,
        key=lambda item: (-item.score, str(item.asset_id), item.start_us, item.end_us),
    ):
        if all(
            item.asset_id != old.asset_id or overlap(item, old) < 0.60 for old in chosen
        ):
            chosen.append(item)
        if len(chosen) >= limit:
            break
    return chosen


def _save(repo, job, page, items, settings, db):
    revision = page.revision + 1
    result = Candidates(revision=revision, items=tuple(items))
    db.execute(
        "INSERT INTO candidates VALUES (?,?,?) ON CONFLICT(job) DO UPDATE SET data=excluded.data, settings=excluded.settings",
        (str(job), result.model_dump_json(), settings.model_dump_json()),
    )
    status = repo.status(job, db).model_copy(update={"candidate_revision": revision})
    db.execute(
        "UPDATE analysis SET status=? WHERE id=?", (status.model_dump_json(), str(job))
    )
    return result


def settings_for(db, job, revision):
    row = db.execute(
        "SELECT settings FROM candidates WHERE job=?", (str(job),)
    ).fetchone()
    return (
        CandidateRequest.model_validate_json(row[0])
        if row
        else CandidateRequest(revision=revision)
    )


def generate_candidates(repo, job, assets, request):
    config = repo.request(job)
    content = request.content or config.content
    if any(mark.asset_id not in config.asset_ids for mark in request.marks):
        raise InvalidEdit("Use timestamps from recordings in this analysis.")
    with repo.connect() as db:
        revision = repo.check_revision(job, request.revision, db)
    windows = []
    have_chunks = False
    for asset in assets:
        source = source_data(repo, job, asset)
        have_chunks = have_chunks or bool(source.regions)
        windows.extend(
            deduplicate(generate(source, request, content, job), request.limit)
        )
    if not have_chunks:
        raise InvalidEdit(
            "Wait for at least one analyzed chunk before generating candidates."
        )
    ranked = deduplicate(windows, request.limit)
    return save_ranked(repo, job, request, revision, ranked)


def save_ranked(repo, job, request, revision, ranked):
    """Preserve manual choices while replacing the generated pool atomically."""
    previous = {item.id: item for item in revision.items}
    items = [
        item.model_copy(
            update={
                "selected": previous[item.id].selected,
                "recommendation": previous[item.id].recommendation,
            }
        )
        if item.id in previous
        else item
        for item in ranked
    ]
    ids = {item.id for item in items}
    items.extend(
        item
        for item in revision.items
        if item.id not in ids and (item.origin == "custom" or item.selected)
    )
    if len(items) > 100:
        raise InvalidEdit(
            "Clear some saved selections before generating more candidates."
        )
    with repo.connect(write=True) as db:
        repo.check_revision(job, request.revision, db)
        return _save(repo, job, revision, items, request, db)


def _candidate(items, identifier):
    candidate = next((item for item in items if item.id == identifier), None)
    if candidate is None:
        raise ExportNotFound("Clip candidate not found.")
    return candidate


def mutate(
    repo,
    job,
    assets,
    request: BoundaryEdit | NewCandidate | Selection | RankRequest,
    identifier=None,
):
    with repo.connect() as db:
        page = repo.check_revision(job, request.revision, db)
        settings = settings_for(db, job, page.revision)
    items = list(page.items)
    if isinstance(request, Selection):
        ids = set(request.ids)
        if ids - {item.id for item in items}:
            raise InvalidEdit("Select existing candidates from this analysis.")
        items = [item.model_copy(update={"selected": item.id in ids}) for item in items]
    elif isinstance(request, RankRequest):
        mapping = {item.id: item.recommendation for item in request.recommendations}
        if len(mapping) != len(request.recommendations) or set(mapping) - {
            item.id for item in items
        }:
            raise InvalidEdit("Supply one recommendation per existing candidate.")
        items = [
            item.model_copy(update={"recommendation": mapping[item.id]})
            if item.id in mapping
            else item
            for item in items
        ]
    else:
        new = isinstance(request, NewCandidate)
        origin = "custom" if new else _candidate(items, identifier).origin
        candidate = None if new else _candidate(items, identifier)
        asset_id = request.asset_id if new else candidate.asset_id
        asset = next((item for item in assets if item.id == asset_id), None)
        if asset is None:
            raise InvalidEdit("Choose a recording from the analysis.")
        source = source_data(repo, job, asset)
        if not any(
            start <= request.start_us < request.end_us <= end
            for start, end in source.regions
        ):
            raise InvalidEdit("Choose a range inside a completed analysis window.")
        updated = score(
            source,
            request.start_us,
            request.end_us,
            settings,
            settings.content or repo.request(job).content,
            job,
            request.id if new else identifier,
            origin,
        )
        updated = updated.model_copy(
            update={
                "recommendation": request.recommendation
                or (candidate.recommendation if candidate else None),
                "selected": candidate.selected if candidate else False,
            }
        )
        if new:
            if len(items) >= 100 or any(item.id == request.id for item in items):
                raise InvalidEdit(
                    "Choose a new candidate identifier within the 100-candidate limit."
                )
            items.append(updated)
        else:
            items[items.index(candidate)] = updated
    if tuple(items) == page.items:
        return page
    with repo.connect(write=True) as db:
        repo.check_revision(job, request.revision, db)
        return _save(repo, job, page, items, settings, db)


def page_candidates(repo, job, offset, limit, agent_order):
    page = repo.candidate_page(job)

    def sort_key(item):
        rank = item.recommendation.rank if agent_order and item.recommendation else None
        return rank or 101, -item.score, item.start_us, str(item.id)

    items = sorted(page.items, key=sort_key)
    return Candidates(
        revision=page.revision,
        items=tuple(items[offset : offset + limit]),
        next_offset=offset + limit if offset + limit < len(items) else None,
    )

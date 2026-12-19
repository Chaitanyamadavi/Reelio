"""A shared, interpretable concept space for queries and locally measured frames."""

import base64
import heapq
import json
import re
from uuid import UUID

import numpy as np

from reelio_core.errors import EditConflict, InvalidEdit
from reelio_core.resources import heavy_work
from reelio_core.store import media_fingerprint
from reelio_gateway.clip import ClipEncoder

from .models import Clip, Dialogue, Frame, Results, Search
from .repository import cached, database, fingerprint, save
from .vision import unit

# Motion, boundary, voice, sound, faces, writing, saliency, clip seconds, lead-in share.
PROFILES = {
    "anime": ((0.22, 0.20, 0.07, 0.10, 0.06, 0.10, 0.25), 6, 0.35),
    "movies": ((0.13, 0.18, 0.13, 0.12, 0.18, 0.04, 0.22), 10, 0.4),
    "podcasts": ((0.03, 0.03, 0.39, 0.18, 0.28, 0.05, 0.04), 24, 0.3),
    "gaming": ((0.32, 0.10, 0.08, 0.21, 0.02, 0.18, 0.09), 8, 0.55),
    "sports": ((0.38, 0.07, 0.04, 0.25, 0.03, 0.02, 0.21), 12, 0.65),
    "live-streams": ((0.16, 0.04, 0.25, 0.25, 0.12, 0.12, 0.06), 16, 0.5),
    "educational": ((0.04, 0.11, 0.19, 0.04, 0.04, 0.46, 0.12), 20, 0.2),
}

SYNONYMS = {
    "red": "crimson scarlet",
    "blue": "azure",
    "green": "emerald",
    "yellow": "gold golden",
    "cyan": "turquoise",
    "magenta": "purple pink",
    "colorful": "colourful vivid saturated",
    "bright": "light white daylight",
    "dark": "black night dim",
    "monochrome": "gray grey grayscale",
    "motion": "fast action moving movement intense chase sports running dynamic",
    "still": "static calm stationary",
    "cut": "transition change boundary cuts switch",
    "face": "faces portrait person people character",
    "group": "crowd multiple",
    "close-up": "close closeup",
    "wide": "landscape establishing",
    "medium": "speaker",
    "detail": "subject object",
    "graphic": "slide presentation diagram",
    "text": "writing title score scoreboard words captions subtitles screen readable",
    "silence": "silent quiet muted pause",
    "speech": "dialogue talking voice speaking spoken talk conversation",
    "loud": "noisy shout cheering sound",
    "impact": "hit burst peak spike explosion",
    "return": "returns reappears recurring",
    "question": "asks asking questions",
}
WORDS = tuple(SYNONYMS)
STOP = set(
    "a an at and are as by clip clips find for from give i in is it me moment moments of on or part scene scenes show that the there this to video was when where which with".split()
)


def tokens(text):
    return set(re.findall(r"[^\W_]+", text.casefold())) - STOP


def embed(tags):
    return tuple(float(name in tags) for name in WORDS)


def pattern(terms):
    return np.array(
        [
            bool(terms & ({name} | set(values.split())))
            for name, values in SYNONYMS.items()
        ],
        dtype=float,
    )


def highlight(moment, profile, dialogue):
    weights, _, _ = PROFILES[profile]
    events = moment.events
    values = (
        moment.motion,
        float("cut" in events),
        max(unit(moment.voiced_ms / 500), float(bool(dialogue))),
        max(
            unit(
                ((moment.energy_dbfs if moment.energy_dbfs is not None else -90) + 50)
                / 40
            ),
            float("impact" in events),
        ),
        float("face" in moment.concepts),
        float(bool(moment.text)),
        moment.saliency[2],
    )
    return unit(
        sum(a * b for a, b in zip(weights, values, strict=True))
        + 0.06 * ("return" in events)
        + 0.05 * ("?" in dialogue)
    )


def query_vector(db, version, query):
    key = fingerprint("clip-query", version, query)
    if (data := cached(db, key)) is None:
        if not heavy_work.acquire(blocking=False):
            raise EditConflict(
                "Wait for the media worker to finish before semantic search."
            )
        try:
            encoder = ClipEncoder()
            if encoder.version != version:
                raise InvalidEdit("The CLIP weights changed. Reindex this source.")
            data = save(db, key, encoder.text(query).astype("<f4").tobytes())
        finally:
            heavy_work.release()
    return np.frombuffer(data, dtype="<f4")


def intervals(db, source, start, end):
    for row in db.execute(
        "SELECT key FROM speech WHERE source=? AND start<? AND end>? ORDER BY start",
        (source, end, start),
    ):
        if data := cached(db, row["key"]):
            yield from Dialogue.model_validate_json(data).segments


def matches(db, asset, source, manifest, request, vector):
    terms = tokens(request.query)
    query = pattern(terms)
    profile = request.profile or manifest["profile"]
    _, seconds, lead = PROFILES[profile]
    duration = manifest["duration"]
    span = min(duration, seconds * 1_000_000)
    for number, key in enumerate(manifest["chunks"]):
        size = manifest.get("chunk_us", 16_000_000)
        left = number * size
        right = left + size
        if right <= request.after_us:
            continue
        chunk = cached(db, key)
        if not chunk:
            raise InvalidEdit("Incomplete media index. Run analysis again.")
        cues = iter(
            sorted(intervals(db, source, left, right), key=lambda c: c.start_us)
        )
        pending = next(cues, None)
        active = []
        for raw in json.loads(chunk)["frames"]:
            frame = Frame.model_validate(raw)
            m = frame.moment
            if m.start_us < request.after_us or (
                request.track and not any(s.track == request.track for s in m.subjects)
            ):
                continue
            while pending and pending.start_us < m.end_us:
                active.append(pending)
                pending = next(cues, None)
            active = [c for c in active if c.end_us > m.start_us]
            dialogue = " ".join(dict.fromkeys(c.text for c in active))[:1024]
            score = highlight(m, profile, dialogue)
            match_us = m.start_us
            if request.query:
                words = tokens(m.text)
                starts = []
                for cue in active:
                    timed = [w for w in cue.words if terms & tokens(w.text)]
                    if timed:
                        for word in timed:
                            if m.start_us <= word.start_us < m.end_us:
                                starts.append(word.start_us)
                                words.update(tokens(word.text))
                    elif terms & tokens(cue.text):
                        words.update(tokens(cue.text))
                        starts.append(max(m.start_us, cue.start_us))
                if starts:
                    match_us = min(starts)
                lexical = len(terms & words) / max(1, len(terms))
                concepts = float(np.dot(query, frame.embedding)) + int(
                    "?" in dialogue and query[-1]
                )
                semantic = concepts / max(1, query.sum())
                neural = 0.0
                if vector is not None and frame.neural:
                    similarity = np.dot(
                        vector,
                        np.frombuffer(base64.b64decode(frame.neural), dtype="<f2"),
                    )
                    neural = unit((similarity - 0.15) / 0.2)
                if not (lexical or semantic or neural):
                    continue
                score = 0.55 * lexical + 0.35 * semantic + 0.40 * neural + 0.08 * score
            if request.timeline:
                start, end = m.start_us, m.end_us
            else:
                start = max(0, min(duration - span, match_us - int(span * lead)))
                end = start + span
            yield Clip(
                asset_id=asset,
                start_us=start,
                end_us=end,
                score=round(score, 5),
                match_us=match_us,
                evidence=m,
                dialogue=dialogue,
            )


def ranked(items, request):
    if request.timeline:
        from itertools import islice

        return tuple(islice(items, request.limit))

    # Bound memory on long recordings. Keep a winner per short time bucket.
    def winners():
        best = None
        for item in items:
            if best and (
                best.asset_id != item.asset_id
                or item.evidence.start_us // 2_000_000
                != best.evidence.start_us // 2_000_000
            ):
                yield best
                best = None
            if best is None or item.score > best.score:
                best = item
        if best:
            yield best

    result = []
    for item in heapq.nlargest(request.limit * 30, winners(), key=lambda x: x.score):
        if any(
            other.asset_id == item.asset_id
            and min(item.end_us, other.end_us) - max(item.start_us, other.start_us)
            > 0.5 * (item.end_us - item.start_us)
            for other in result
        ):
            continue
        result.append(item)
        if len(result) >= request.limit:
            break
    return tuple(result)


def search(store, project, request: Search):
    available = {a.id for a in store.load(project).assets if a.kind == "video"}
    if request.asset_id and request.asset_id not in available:
        raise InvalidEdit("Choose a video in this project.")
    indexes = {}
    warnings = []
    with database(store, project) as db:
        for row in db.execute("SELECT * FROM catalog ORDER BY asset"):
            asset = UUID(row["asset"])
            if asset not in available or request.asset_id and asset != request.asset_id:
                continue
            if list(media_fingerprint(store.media_path(project, asset))) != json.loads(
                row["identity"]
            ):
                warnings.append("A source changed. Run analysis again.")
                continue
            manifest = json.loads(row["manifest"])
            indexes[asset] = (row["source"], manifest)
            warnings.extend(manifest["warnings"])

        def stream():
            for asset, (source, manifest) in indexes.items():
                vector = None
                if request.query and manifest["clip"]:
                    try:
                        vector = query_vector(db, manifest["clip"], request.query)
                    except (InvalidEdit, EditConflict) as exc:
                        warnings.append(
                            f"{exc} Showing local concept and text matches."
                        )
                yield from matches(db, asset, source, manifest, request, vector)

        result = ranked(stream(), request)
    return Results(
        indexed=tuple(indexes), matches=result, warnings=tuple(dict.fromkeys(warnings))
    )

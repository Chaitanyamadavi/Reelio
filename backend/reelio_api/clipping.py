import asyncio
import os
import re
import subprocess
from hashlib import sha256
from importlib.util import find_spec
from pathlib import Path
from threading import Event
from typing import Annotated, Literal
from uuid import UUID, uuid5

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError

from reelio_clipping.advanced import beat_grid
from reelio_clipping.analysis import (
    PICTURE_VERSION,
    SIGNALS,
    AnalysisJobs,
    assets_for,
    camera_samples,
    store_input,
)
from reelio_clipping.batches import BatchExports
from reelio_clipping.candidates import (
    generate_candidates,
    mutate,
    page_candidates,
    save_ranked,
    source_data,
)
from reelio_clipping.duration import adjust_duration
from reelio_clipping.highlights import SHORTS_MINIMUM, SHORTS_TARGET, rank_shorts
from reelio_clipping.models import (
    AnalysisRequest,
    AnalysisStatus,
    Batch,
    BatchPage,
    BatchRequest,
    BoundaryEdit,
    Candidate,
    CandidateRequest,
    Candidates,
    ChatInput,
    MediaSummary,
    NewCandidate,
    Produce,
    Production,
    RankRequest,
    Review,
    Segment,
    SegmentPage,
    Selection,
    Short,
    ShortWindow,
    Style,
    TranscriptInput,
    Variant,
    output_layout,
)
from reelio_clipping.production import (
    STYLES,
    caption_short,
    check_footage,
    produce,
    whole_video,
)
from reelio_clipping.repository import Repository
from reelio_clipping.templates import (
    REGISTRY,
    ApplyLook,
    ApplyTemplates,
    FullVideo,
    Template,
    current_short,
    restyle,
)
from reelio_clipping.voice import VOICE_VERSION
from reelio_clipping.youtube import upload_private
from reelio_core.camera_models import OutputLayout
from reelio_core.cut import TimelineState, TrimClip, apply_cut
from reelio_core.errors import ExportNotFound, InvalidEdit, MediaTooLarge, ProjectError
from reelio_core.models import MAX_TIMESTAMP_US, Timestamp
from reelio_core.store import media_fingerprint
from reelio_core.typography import Preset, edit_text, resolve_text
from reelio_director.draft import Treatment
from reelio_intelligence.models import Dialogue
from reelio_render.control import RenderCancelled, RenderControl, render_control
from reelio_render.ffmpeg import build_plan
from reelio_render.jobs import ExportStatus, proposal_key
from reelio_transcribe.jobs import runtime_signature
from reelio_transcribe.models import MODEL_DOWNLOAD_MB, TranscriptionOptions

from .editing import ExportRequest, Jobs, RevisionRequest
from .projects import Store, _video_thumbnail, repository_root
from .security import editor_request
from .typography import transcriptions

router = APIRouter(prefix="/api/projects/{project_id}/clipping", tags=["clipping"])
catalog = APIRouter(prefix="/api/clipping", tags=["clipping"])
analyses = AnalysisJobs(
    os.environ.get("REELIO_FFMPEG", "ffmpeg"),
    Path(repository_root, os.environ.get("REELIO_WHISPER_CACHE", "data/whisper")),
)
batches = BatchExports()

OFFSET = Annotated[int, Query(ge=0, le=1_000_000)]
LIMIT = Annotated[int, Query(ge=1, le=100)]


class StyleEntry(BaseModel):
    id: str
    style: Style


class AnalysisPage(BaseModel):
    items: tuple[AnalysisStatus, ...]
    next_offset: int | None = None


class InputReceipt(BaseModel):
    asset_id: UUID
    kind: Literal["transcript", "chat"]
    count: int


class ExistingTranscript(BaseModel):
    transcript_id: UUID


class BatchControl(BaseModel):
    project_id: UUID | None = None


def _asset(projects, project_id, asset_id):
    asset = next(
        (item for item in projects.load(project_id).assets if item.id == asset_id), None
    )
    if asset is None:
        raise ExportNotFound("Recording not found in this project.")
    return asset


@router.put("/inputs/{kind}")
async def load_input(
    project_id: UUID,
    kind: Literal["transcript", "chat"],
    request: Request,
    projects: Store,
) -> InputReceipt:
    from anyio import to_thread

    limit = 16 * 1024 * 1024
    buffer = bytearray()
    async for chunk in request.stream():
        if len(buffer) + len(chunk) > limit:
            raise MediaTooLarge("Transcript and chat inputs must be at most 16 MiB.")
        buffer.extend(chunk)
    try:
        model = TranscriptInput if kind == "transcript" else ChatInput
        body = model.model_validate_json(buffer)
    except ValidationError as error:
        raise InvalidEdit(error.errors()[0]["msg"]) from error

    def save():
        repo = Repository(projects, project_id)
        asset = _asset(projects, project_id, body.asset_id)
        store_input(repo, asset, body)
        return InputReceipt(
            asset_id=asset.id,
            kind=kind,
            count=len(body.cues if kind == "transcript" else body.events),
        )

    return await to_thread.run_sync(save)


@router.post("/inputs/existing-transcript")
def reuse_transcript(
    project_id: UUID, body: ExistingTranscript, projects: Store
) -> InputReceipt:
    transcript = transcriptions.load(projects, project_id, body.transcript_id)
    asset = _asset(projects, project_id, transcript.asset_id)
    supplied = _timed_input(transcript)
    store_input(Repository(projects, project_id), asset, supplied)
    return InputReceipt(asset_id=asset.id, kind="transcript", count=len(supplied.cues))


def _timed_input(transcript):
    from reelio_core.models import TimedText

    return TranscriptInput(
        asset_id=transcript.asset_id,
        cues=tuple(
            TimedText.model_validate(item.model_dump(exclude={"id"}))
            for item in transcript.segments
        ),
    )


def _saved_transcript(projects, project_id, asset, repo):
    raw = repo.input(asset.id, "transcript")
    if raw:
        supplied = TranscriptInput.model_validate_json(raw)
        if supplied.cues:
            return supplied
    directory = projects.transcripts_directory(project_id)
    paths = (p for p in directory.glob("*.json") if not p.is_symlink() and p.is_file())
    for path in sorted(paths, key=lambda p: p.stat().st_mtime_ns, reverse=True):
        try:
            saved = transcriptions.load(projects, project_id, UUID(path.stem))
            if (
                saved.asset_id == asset.id
                and saved.segments
                and saved.duration_us == asset.duration_us
            ):
                return _timed_input(saved)
        except (ValueError, ProjectError):
            continue
    return None


class HighlightSource(BaseModel):
    full_transcription: bool = True
    faces: bool = False
    asset_id: UUID


@router.post("/highlights/analysis", status_code=202)
def analyze_highlights(
    project_id: UUID, body: HighlightSource, projects: Store
) -> AnalysisStatus:
    asset = _asset(projects, project_id, body.asset_id)
    if asset.kind != "video" or (asset.duration_us or 0) < SHORTS_MINIMUM:
        raise InvalidEdit("Generate Shorts needs a video at least 15 seconds long.")
    repo = Repository(projects, project_id)
    transcript = _saved_transcript(projects, project_id, asset, repo)
    options = TranscriptionOptions()
    speech = "none"
    if transcript:
        speech = "auto"
    elif body.full_transcription and asset.has_audio and find_spec("faster_whisper"):
        for model in MODEL_DOWNLOAD_MB:
            directory = analyses.cache / f"models--Systran--faster-whisper-{model}"
            if any((directory / "snapshots").glob("*/model.bin")):
                speech = "auto"
                options = TranscriptionOptions(model=model)
                break

    faces = body.faces and find_spec("cv2") is not None
    # A dedicated job keeps the manual workspace's candidates and edits intact.
    identity = media_fingerprint(projects.media_path(project_id, asset.id))
    key = sha256(
        f"shorts-v1:picture-{PICTURE_VERSION}:{faces}:voice-{VOICE_VERSION}:{identity}:{speech}:{options.model}".encode()
    )
    if transcript:
        key.update(transcript.model_dump_json().encode())
    elif speech == "auto":
        key.update(runtime_signature(analyses.cache, options).encode())
    identifier = uuid5(asset.id, key.hexdigest())
    request = AnalysisRequest(
        asset_ids=(asset.id,),
        speech=speech,
        faces=faces,
        transcription=options,
        request_id=identifier,
    )
    return analyses.start(
        projects,
        project_id,
        request,
        resume=identifier,
        transcript=transcript,
        reuse_samples=True,
    )


class HighlightRank(RevisionRequest):
    window: ShortWindow | None = None
    skip_rejected: bool = True
    target: Annotated[int, Field(ge=1, le=15, strict=True)] = SHORTS_TARGET
    mode: Literal["auto", "voice_reactions", "visual_first", "dialogue"] = "auto"


class HighlightPicks(Candidates):
    alternatives: tuple[Candidate, ...] = ()
    target: int = SHORTS_TARGET
    reason: str | None = None


@router.post("/analyses/{job_id}/highlights")
def rank_highlights(
    project_id: UUID, job_id: UUID, body: HighlightRank, projects: Store
) -> HighlightPicks:
    repo, assets = _sources(projects, project_id, job_id)
    if len(assets) != 1 or repo.status(job_id).status != "succeeded":
        raise InvalidEdit("Finish analyzing one video before ranking Shorts.")
    seconds = 22
    if body.window:
        seconds = min(body.window.max_seconds, max(seconds, body.window.min_seconds))
    settings = CandidateRequest(
        revision=body.revision, duration_us=seconds * 1_000_000, limit=40
    )
    with repo.connect() as db:
        revision = repo.check_revision(job_id, body.revision, db)
        rejected = ()
        if body.window and body.skip_rejected:
            # A different framing or a slightly shifted cut can move the payoff.
            # Exclude both the anchor and the center of each rejected source range.
            rejected = {
                mark
                for row in db.execute(
                    """SELECT json_extract(data, '$.moment_us'),
                              (json_extract(data, '$.start_us') + json_extract(data, '$.end_us')) / 2
                       FROM shorts WHERE json_extract(data, '$.asset_id')=?
                       AND json_extract(data, '$.review')='rejected'""",
                    (str(assets[0].id),),
                )
                for mark in row
                if mark is not None
            }
    source = source_data(repo, job_id, assets[0])
    matches = ()
    if (
        body.window
        and body.mode != "voice_reactions"
        and (projects.visual_directory(project_id) / "intelligence.sqlite3").is_file()
    ):
        from reelio_intelligence.models import Search
        from reelio_intelligence.ranking import search

        matches = search(
            projects, project_id, Search(asset_id=assets[0].id, limit=50)
        ).matches
    picks, ranked, reason = rank_shorts(
        source,
        settings,
        job_id,
        body.mode,
        body.target,
        window=body.window,
        matches=matches,
        rejected=rejected,
    )
    pool = save_ranked(repo, job_id, settings, revision, ranked)
    return HighlightPicks(
        revision=pool.revision,
        items=pool.items[: len(picks)],
        reason=reason,
        target=body.target,
        alternatives=pool.items[len(picks) : len(ranked)],
    )


@catalog.get("/styles")
def styles() -> tuple[StyleEntry, ...]:
    return tuple(StyleEntry(id=key, style=style) for key, style in STYLES.items())


@router.get("/styles")
def project_styles(project_id: UUID, projects: Store) -> tuple[StyleEntry, ...]:
    with Repository(projects, project_id).connect() as db:
        custom = tuple(
            StyleEntry(id=row["id"], style=Style.model_validate_json(row["value"]))
            for row in db.execute("SELECT * FROM styles ORDER BY id").fetchall()
        )
    return (*styles(), *custom)


@router.put("/styles/{style_id}")
def save_style(
    project_id: UUID, style_id: UUID, body: Style, projects: Store
) -> StyleEntry:
    with Repository(projects, project_id).connect(write=True) as db:
        if (
            db.execute("SELECT count(*) FROM styles").fetchone()[0] >= 40
            and not db.execute(
                "SELECT 1 FROM styles WHERE id=?", (str(style_id),)
            ).fetchone()
        ):
            raise InvalidEdit("A project can save up to 40 custom clipping styles.")
        db.execute(
            "INSERT INTO styles VALUES (?,?) ON CONFLICT(id) DO UPDATE SET value=excluded.value",
            (str(style_id), body.model_dump_json()),
        )
    return StyleEntry(id=str(style_id), style=body)


@router.post("/analyses", status_code=202)
def start_analysis(
    project_id: UUID, body: AnalysisRequest, projects: Store, request: Request
) -> AnalysisStatus:
    if body.transcription.allow_download and not editor_request(request):
        raise InvalidEdit("Approve model installation from the Reelio editor.")
    return analyses.start(projects, project_id, body)


@router.get("/analyses")
def list_analyses(
    project_id: UUID, projects: Store, offset: OFFSET = 0, limit: LIMIT = 15
) -> AnalysisPage:
    repo = Repository(projects, project_id)
    with repo.connect() as db:
        rows = list(
            db.execute(
                "SELECT id FROM analysis ORDER BY sequence DESC LIMIT ? OFFSET ?",
                (limit + 1, offset),
            )
        )
    return AnalysisPage(
        items=tuple(analyses.status(repo, UUID(row[0])) for row in rows[:limit]),
        next_offset=offset + limit if len(rows) > limit else None,
    )


@router.get("/analyses/{job_id}")
def analysis_status(project_id: UUID, job_id: UUID, projects: Store) -> AnalysisStatus:
    return analyses.status(Repository(projects, project_id), job_id)


@router.post("/analyses/{job_id}/cancel")
def cancel_analysis(project_id: UUID, job_id: UUID, projects: Store) -> AnalysisStatus:
    return analyses.cancel(Repository(projects, project_id), job_id)


@router.post("/analyses/{job_id}/resume")
def resume_analysis(project_id: UUID, job_id: UUID, projects: Store) -> AnalysisStatus:
    repo = Repository(projects, project_id)
    return analyses.start(projects, project_id, repo.request(job_id), resume=job_id)


@router.get("/analyses/{job_id}/transcript")
def transcript(
    project_id: UUID,
    job_id: UUID,
    projects: Store,
    asset_id: UUID | None = None,
    start_us: Annotated[int, Query(ge=0, le=MAX_TIMESTAMP_US)] = 0,
    end_us: Annotated[int, Query(ge=0, le=MAX_TIMESTAMP_US)] = MAX_TIMESTAMP_US,
    q: Annotated[str, Query(max_length=120)] = "",
    offset: OFFSET = 0,
    limit: LIMIT = 20,
    include_words: bool = False,
) -> SegmentPage:
    if start_us >= end_us:
        raise InvalidEdit("Choose an increasing transcript time range.")
    return Repository(projects, project_id).segments(
        job_id, asset_id, start_us, end_us, q.strip(), offset, limit, include_words
    )


def _sources(projects, project_id, job_id):
    repo = Repository(projects, project_id)
    return repo, assets_for(projects, project_id, repo.request(job_id))


@router.get("/analyses/{job_id}/summary")
def summary(project_id: UUID, job_id: UUID, projects: Store) -> list[MediaSummary]:
    repo, assets = _sources(projects, project_id, job_id)
    return repo.summaries(job_id, assets)


@router.post("/analyses/{job_id}/candidates/generate")
def generate(
    project_id: UUID, job_id: UUID, body: CandidateRequest, projects: Store
) -> Candidates:
    repo, assets = _sources(projects, project_id, job_id)
    result = generate_candidates(repo, job_id, assets, body)
    return (
        page_candidates(repo, job_id, 0, min(body.limit, 20), False)
        if result.items
        else result
    )


@router.get("/analyses/{job_id}/candidates")
def list_candidates(
    project_id: UUID,
    job_id: UUID,
    projects: Store,
    offset: OFFSET = 0,
    limit: LIMIT = 20,
    agent_order: bool = False,
) -> Candidates:
    return page_candidates(
        Repository(projects, project_id), job_id, offset, limit, agent_order
    )


@router.post("/analyses/{job_id}/candidates/rank")
def rank(
    project_id: UUID, job_id: UUID, body: RankRequest, projects: Store
) -> Candidates:
    repo, assets = _sources(projects, project_id, job_id)
    mutate(repo, job_id, assets, body)
    return page_candidates(repo, job_id, 0, 20, True)


@router.post("/analyses/{job_id}/candidates/select")
def select(
    project_id: UUID, job_id: UUID, body: Selection, projects: Store
) -> Candidates:
    repo, assets = _sources(projects, project_id, job_id)
    mutate(repo, job_id, assets, body)
    return page_candidates(repo, job_id, 0, 20, False)


@router.post("/analyses/{job_id}/candidates")
def custom(
    project_id: UUID, job_id: UUID, body: NewCandidate, projects: Store
) -> Candidate:
    repo, assets = _sources(projects, project_id, job_id)
    return next(
        item for item in mutate(repo, job_id, assets, body).items if item.id == body.id
    )


@router.get("/analyses/{job_id}/candidates/{candidate_id}")
def candidate(
    project_id: UUID, job_id: UUID, candidate_id: UUID, projects: Store
) -> Candidate:
    repo = Repository(projects, project_id)
    item = next(
        (item for item in repo.candidate_page(job_id).items if item.id == candidate_id),
        None,
    )
    if item is None:
        raise ExportNotFound("Clip candidate not found.")
    return item


@router.put("/analyses/{job_id}/candidates/{candidate_id}")
def boundaries(
    project_id: UUID,
    job_id: UUID,
    candidate_id: UUID,
    body: BoundaryEdit,
    projects: Store,
) -> Candidate:
    repo, assets = _sources(projects, project_id, job_id)
    return next(
        item
        for item in mutate(repo, job_id, assets, body, candidate_id).items
        if item.id == candidate_id
    )


@router.post("/analyses/{job_id}/shorts")
def generate_shorts(
    project_id: UUID, job_id: UUID, body: Produce, projects: Store
) -> Production:
    return produce(projects, Repository(projects, project_id), job_id, body)


class ShortPage(BaseModel):
    items: tuple[Short, ...]
    next_offset: int | None = None


@router.get("/shorts")
def generated_projects(
    project_id: UUID, projects: Store, offset: OFFSET = 0, limit: LIMIT = 20
) -> ShortPage:
    with Repository(projects, project_id).connect() as db:
        rows = db.execute(
            "SELECT data FROM shorts ORDER BY rowid DESC LIMIT ? OFFSET ?",
            (limit + 1, offset),
        ).fetchall()
    items = []
    for row in rows[:limit]:
        item = Short.model_validate_json(row[0])
        snapshot = projects.project_snapshot(item.project_id)
        items.append(
            current_short(item, snapshot.project, snapshot.revision)
            if item.template_id
            else item.model_copy(
                update={"revision": snapshot.revision, "name": snapshot.project.name}
            )
        )
    return ShortPage(
        items=tuple(items), next_offset=offset + limit if len(rows) > limit else None
    )


def _short(db, short_id: UUID) -> Short:
    row = db.execute("SELECT data FROM shorts WHERE id=?", (str(short_id),)).fetchone()
    if not row:
        raise ExportNotFound("Generated short not found.")
    return Short.model_validate_json(row[0])


def _save_short(db, short: Short, **changes) -> Short:
    saved = short.model_copy(update=changes)
    db.execute(
        "UPDATE shorts SET data=? WHERE id=?",
        (saved.model_dump_json(), str(saved.project_id)),
    )
    return saved


@router.get("/templates")
def template_catalog(project_id: UUID, projects: Store) -> list[Template]:
    projects.load(project_id)
    return list(REGISTRY.values())


@router.post("/whole")
async def whole(
    project_id: UUID, body: FullVideo, projects: Store, request: Request
) -> Production:
    # Propagate a cancelled import to FFmpeg even during a long whole-video
    # camera pass. The regular analysis and export jobs have their own controls.
    stop = Event()
    token = render_control.set(RenderControl("eco", stop))

    def build():
        return whole_video(projects, Repository(projects, project_id), body)

    try:
        task = asyncio.create_task(asyncio.to_thread(build))
        while not task.done():
            await asyncio.wait([task], timeout=0.4)
            if not task.done() and await request.is_disconnected():
                stop.set()
                break
        return await task
    except RenderCancelled as e:
        raise InvalidEdit("Template processing cancelled.") from e
    except ValidationError as e:
        raise InvalidEdit(e.errors()[0]["msg"]) from e
    finally:
        stop.set()
        render_control.reset(token)


@router.put("/template")
def apply_project_template(
    project_id: UUID, body: ApplyLook, projects: Store
) -> TimelineState:
    snapshot = projects.export_snapshot(project_id, body.revision)
    signals = ()
    state = snapshot.timeline.production
    recipe = body.look.recipe.resolve() if body.look.recipe else None
    beats = ()
    definition = REGISTRY.get(
        body.look.template_id or (state.key if state else "clean-captions")
    )
    if definition and (
        recipe or not (definition.background or body.look.background or body.look.crop)
    ):
        tracks = snapshot.timeline.tracks
        if tracks and tracks[0].clips:
            asset = _asset(projects, project_id, tracks[0].clips[0].asset_id)
            if asset.kind == "video":
                beats = beat_grid(projects, project_id, asset, recipe, snapshot.assets)
                signals = camera_samples(
                    projects,
                    Repository(projects, project_id),
                    asset,
                    definition.style,
                    os.environ.get("REELIO_FFMPEG", "ffmpeg"),
                    recipe=recipe,
                )
    try:
        return projects.edit_timeline(
            project_id,
            body.revision,
            lambda p: restyle(p, body.look, signals=signals, beats=beats),
        )
    except ValidationError as e:
        raise InvalidEdit(e.errors()[0]["msg"]) from e


@router.get("/shorts/{short_id}")
def read_short(project_id: UUID, short_id: UUID, projects: Store) -> Short:
    with Repository(projects, project_id).connect() as db:
        short = _short(db, short_id)
    snapshot = projects.project_snapshot(short_id)
    return current_short(short, snapshot.project, snapshot.revision)


@router.put("/templates")
def apply_templates(
    project_id: UUID, body: ApplyTemplates, projects: Store
) -> ShortPage:
    repo = Repository(projects, project_id)
    if len({x.project_id for x in body.items}) != len(body.items):
        raise InvalidEdit("Choose each short once.")
    look = body.look
    ids = {look.facecam_id, look.background.asset_id if look.background else None}
    recipe = look.recipe.resolve() if look.recipe else None
    if recipe and recipe.music_id:
        ids.add(recipe.music_id)
    if look.showcase:
        ids.update([look.showcase.artwork_id, look.showcase.avatar_id])
    ids.discard(None)
    # Validate the entire selection before publishing any timeline edits.
    pending = []
    parent = projects.load(project_id)
    with repo.connect() as db:
        for target in body.items:
            short = _short(db, target.project_id)
            project = projects.export_snapshot(short.project_id, target.revision)
            existing = {a.id for a in project.assets}
            extra = tuple(a for a in parent.assets if a.id in ids - existing)
            if len(extra) != len(ids - existing):
                raise InvalidEdit("Choose imported background or branding media.")
            project = project.model_copy(update={"assets": (*project.assets, *extra)})
            signals = []
            beats = (
                beat_grid(
                    projects,
                    project_id,
                    _asset(projects, project_id, short.asset_id),
                    recipe,
                    parent.assets,
                )
                if recipe
                else ()
            )
            smart = look.canvas and look.canvas.framing.mode == "smart"
            if short.analysis_id and (look.template_id or recipe or smart):
                rows = db.execute(
                    "SELECT signals FROM chunk WHERE job=? AND asset=? AND start<? AND end>? ORDER BY start",
                    (
                        str(short.analysis_id),
                        str(short.asset_id),
                        short.end_us,
                        short.start_us,
                    ),
                )
                signals = [
                    signal for row in rows for signal in SIGNALS.validate_json(row[0])
                ]
            elif (
                smart
                or recipe
                or look.template_id
                and not (look.background or look.crop)
            ):
                definition = REGISTRY.get(
                    look.template_id or short.template_id or "clean-captions"
                )
                if definition and (smart or recipe or not definition.background):
                    signals = camera_samples(
                        projects,
                        repo,
                        _asset(projects, project_id, short.asset_id),
                        definition.style.model_copy(update={"camera": "auto"})
                        if smart
                        else definition.style,
                        os.environ.get("REELIO_FFMPEG", "ffmpeg"),
                        recipe=recipe,
                    )
            try:
                timeline = restyle(project, look, short, signals, beats)
            except ValidationError as e:
                raise InvalidEdit(e.errors()[0]["msg"]) from e
            pending.append((target, short, project, timeline))
    result = []
    for target, short, project, timeline in pending:
        projects.share_short_assets(project_id, short.project_id, target.revision, ids)
        with repo.connect(write=True) as db:
            state = projects.edit_timeline(
                short.project_id, target.revision, lambda _, new=timeline: new
            )
            saved = current_short(
                short,
                project.model_copy(update={"timeline": state.timeline}),
                state.revision,
            )
            layouts = {} if look.template_id else dict(saved.layouts)
            if timeline.production and timeline.production.layout:
                layouts["vertical"] = timeline.production.layout
                if look.template_id:
                    layouts["horizontal"] = timeline.production.layout
            result.append(_save_short(db, saved, layouts=layouts))
    return ShortPage(items=tuple(result))


@router.put("/shorts/{short_id}/saved-captions")
def apply_saved_captions(
    project_id: UUID, short_id: UUID, body: RevisionRequest, projects: Store
) -> Short:
    repo = Repository(projects, project_id)
    with repo.connect(write=True) as db:
        short = _short(db, short_id)
        project = projects.export_snapshot(short_id, body.revision)
        short = current_short(short, project, body.revision)
        if short.captioned:
            return short
        asset = _asset(projects, project_id, short.asset_id)
        saved = _saved_transcript(projects, project_id, asset, repo)
        cues = (
            [
                c
                for c in saved.cues
                if c.start_us < short.end_us and c.end_us > short.start_us
            ]
            if saved
            else []
        )
        if not cues and short.analysis_id:
            rows = db.execute(
                "SELECT cue FROM transcript WHERE job=? AND asset=? AND start<? AND end>? ORDER BY start LIMIT 800",
                (str(short.analysis_id), str(asset.id), short.end_us, short.start_us),
            )
            cues = [Segment.model_validate_json(row[0]).cue for row in rows]
        if not cues:
            raise HTTPException(
                status_code=404, detail="No saved dialogue in this interval."
            )
        dialogue = Dialogue(
            asset_id=asset.id,
            start_us=short.start_us,
            end_us=short.end_us,
            segments=tuple(cues),
            words_per_minute=0,
            questions=0,
        )
        definition = REGISTRY.get(short.template_id)
        preset = definition.style.captions if definition else None
        state = projects.edit_timeline(
            short_id,
            body.revision,
            lambda p: caption_short(p, dialogue, preset or "podcast"),
        )
        return _save_short(
            db,
            short,
            revision=state.revision,
            captioned=True,
            review="pending",
            thumbnail_us=None,
        )


@router.get("/archive")
def archive(
    project_id: UUID,
    batch: Annotated[list[UUID], Query(max_length=40)],
    short: Annotated[list[UUID], Query(max_length=40)],
    projects: Store,
):
    if not batch or len(batch) != len(short):
        raise InvalidEdit("Choose a completed export for each video.")
    return bundle(
        project_id,
        [
            DownloadEntry(batch_id=b, short_id=s)
            for b, s in zip(batch, short, strict=True)
        ],
        projects,
    )


class DownloadEntry(BaseModel):
    batch_id: UUID
    short_id: UUID


@router.post("/downloads")
def bundle(
    project_id: UUID,
    body: Annotated[list[DownloadEntry], Field(min_length=1, max_length=40)],
    projects: Store,
):
    """Stream completed MP4s in a single ZIP, without loading them into RAM."""
    from zipfile import ZipFile

    from fastapi.responses import StreamingResponse

    repo = Repository(projects, project_id)
    files = [
        batches.video(projects, repo, item.batch_id, item.short_id, False)
        for item in body
    ]

    class Buffer:
        def __init__(self):
            self.data = bytearray()

        def write(self, b):
            self.data.extend(b)
            return len(b)

        def flush(self):
            pass

        def take(self):
            chunk = bytes(self.data)
            self.data.clear()
            return chunk

    def stream():
        sink = Buffer()
        with ZipFile(sink, "w") as archive:
            for index, (path, name) in enumerate(files, 1):
                safe = re.sub(r"[^\w .-]", "_", name)[:100]
                with (
                    path.open("rb") as src,
                    archive.open(
                        f"{index:02d}-{safe}.mp4", "w", force_zip64=True
                    ) as dest,
                ):
                    while chunk := src.read(1024 * 1024):
                        dest.write(chunk)
                        yield sink.take()
        yield sink.take()

    return StreamingResponse(
        stream(),
        media_type="application/zip",
        headers={"Content-Disposition": "attachment; filename=reelio.zip"},
    )


class ReviewRequest(RevisionRequest):
    review: Review


@router.put("/shorts/{short_id}/review")
def review_short(
    project_id: UUID, short_id: UUID, body: ReviewRequest, projects: Store
) -> Short:
    with Repository(projects, project_id).connect(write=True) as db:
        short = _short(db, short_id)
        project = projects.export_snapshot(short_id, body.revision)
        changes = {}
        if body.review == "approved":
            dialogue = " ".join(
                cue.text for cue in resolve_text(project.timeline)
            ).strip()
            title = short.title or (dialogue.split(". ")[0] if dialogue else short.name)
            changes["title"] = re.sub(r"[<>]", "", title)[:100].strip() or "Highlight"
            changes["description"] = (
                short.description
                or re.sub(r"[<>]", "", dialogue or f"A highlight from {short.name}.")[
                    :500
                ]
            )
        return _save_short(
            db, short, revision=body.revision, review=body.review, **changes
        )


class ApplyShortCaptions(RevisionRequest):
    run_id: UUID
    additional_runs: tuple[UUID, ...] = Field(default=(), max_length=59)
    preset: Preset = "podcast"


@router.put("/shorts/{short_id}/captions")
def save_short_captions(
    project_id: UUID,
    short_id: UUID,
    body: ApplyShortCaptions,
    projects: Store,
    request: Request,
) -> Short:
    with Repository(projects, project_id).connect(write=True) as db:
        short = _short(db, short_id)
        dialogue = None
        for run_id in (body.run_id, *body.additional_runs):
            run = request.app.state.workflows.journal.get(short_id, run_id)
            task = run.tasks.get("analysis")
            if (
                run.status != "succeeded"
                or run.workflow.revision != body.revision
                or not task
                or not task.approved
                or not isinstance(task.artifact, Dialogue)
                or short.asset_id != task.artifact.asset_id
            ):
                raise InvalidEdit(
                    "Choose an approved clip transcript from this short's current revision."
                )
            part = task.artifact
            if dialogue is not None:
                if part.start_us != dialogue.end_us:
                    raise InvalidEdit("Transcript intervals must be consecutive.")
                dialogue = dialogue.model_copy(
                    update={
                        "segments": (*dialogue.segments, *part.segments),
                        "end_us": part.end_us,
                    }
                )
            else:
                dialogue = part
        state = projects.edit_timeline(
            short_id,
            body.revision,
            lambda project: caption_short(project, dialogue, body.preset),
        )
        return _save_short(
            db,
            short,
            revision=state.revision,
            captioned=True,
            review="pending",
            thumbnail_us=None,
        )


class DurationStep(RevisionRequest):
    edge: Literal["start", "end"]
    seconds: int = Field(strict=True, ge=-1, le=1)


@router.put("/shorts/{short_id}/duration")
def step_duration(
    project_id: UUID, short_id: UUID, body: DurationStep, projects: Store
) -> Short:
    if not body.seconds:
        raise InvalidEdit("Add or remove one second.")
    with Repository(projects, project_id).connect(write=True) as db:
        short = _short(db, short_id)
        project = projects.export_snapshot(short_id, body.revision)
        timeline = adjust_duration(project, short, body.edge, body.seconds)
        state = projects.edit_timeline(short_id, body.revision, lambda _: timeline)
        saved = current_short(
            short,
            project.model_copy(update={"timeline": state.timeline}),
            state.revision,
        )
        return _save_short(
            db, saved, review="pending", thumbnail_us=None, proposal_revision=None
        )


class ShortEdit(RevisionRequest):
    start_us: Timestamp
    end_us: Timestamp
    corrections: dict[UUID, str] = Field(default_factory=dict, max_length=800)


@router.put("/shorts/{short_id}/edit")
def edit_short(
    project_id: UUID, short_id: UUID, body: ShortEdit, projects: Store
) -> Short:
    def edit(project):
        tracks = project.timeline.tracks
        if not tracks or len(tracks[0].clips) != 1 or project.timeline.scenes:
            raise InvalidEdit("Use Open timeline to trim a multi-scene short.")
        clip = tracks[0].clips[0]
        if (
            body.end_us <= body.start_us
            or body.start_us < clip.source_start_us
            or body.end_us > clip.source_end_us
        ):
            raise InvalidEdit("Choose a positive range inside the current cut.")
        timeline = apply_cut(
            project,
            TrimClip(
                clip_id=clip.id,
                source_start_us=body.start_us,
                source_end_us=body.end_us,
            ),
        )
        for cue_id, text in body.corrections.items():
            timeline = edit_text(
                project.model_copy(update={"timeline": timeline}),
                cue_id,
                {"text": text},
            )
        if short.minimum_us:
            check_footage(build_plan(project.model_copy(update={"timeline": timeline})))
        return timeline

    with Repository(projects, project_id).connect(write=True) as db:
        short = _short(db, short_id)
        state = projects.edit_timeline(short_id, body.revision, edit)
        return _save_short(
            db,
            short,
            revision=state.revision,
            start_us=body.start_us,
            end_us=body.end_us,
            duration_us=body.end_us - body.start_us,
            footage_us=body.end_us - body.start_us,
            thumbnail_us=None,
            review="pending",
        )


class LayoutRequest(RevisionRequest):
    layout: OutputLayout


@router.put("/shorts/{short_id}/layouts/{format}")
def save_layout(
    project_id: UUID,
    short_id: UUID,
    format: Variant,
    body: LayoutRequest,
    projects: Store,
) -> Short:
    with Repository(projects, project_id).connect(write=True) as db:
        short = _short(db, short_id)
        snapshot = projects.export_snapshot(short_id, body.revision)
        original = short.layouts.get(format, OutputLayout())
        if (body.layout.showcase, body.layout.facecam_id) != (
            original.showcase,
            original.facecam_id,
        ):
            raise InvalidEdit("Change composition assets when choosing a template.")
        revision = body.revision
        state = snapshot.timeline.production
        if format == "vertical" and state:
            updated = state.model_copy(update={"layout": body.layout})
            background = (
                snapshot.timeline.background
                if body.layout.framing == "timeline"
                else None
            )
            revision = projects.edit_timeline(
                short_id,
                revision,
                lambda p: p.timeline.model_copy(
                    update={"production": updated, "background": background}
                ),
            ).revision
            short = short.model_copy(update={"background": background})
        return _save_short(
            db,
            short,
            revision=revision,
            layouts={**short.layouts, format: body.layout},
            review="pending",
        )


class PreviewRequest(ExportRequest):
    before: bool = False
    regenerate: bool = False
    format: Variant = "vertical"


@router.post("/shorts/{short_id}/preview", status_code=202)
def preview_short(
    project_id: UUID,
    short_id: UUID,
    body: PreviewRequest,
    projects: Store,
    exports: Jobs,
) -> ExportStatus:
    with Repository(projects, project_id).connect() as db:
        short = _short(db, short_id)
    if short.minimum_us:
        check_footage(build_plan(projects.export_snapshot(short_id, body.revision)))
    return exports.start(
        projects,
        short_id,
        body.revision,
        mode=body.mode,
        preview=True,
        minimum_us=short.minimum_us,
        regenerate=body.regenerate,
        preview_timeline=projects.export_snapshot(
            short_id, body.revision
        ).timeline.source_cut()
        if body.before
        else None,
        layout=None
        if body.format == "vertical" and (short.template_id or body.before)
        else output_layout(body.format, short.layouts.get(body.format)),
    )


@router.post("/batches", status_code=202)
def queue_exports(
    project_id: UUID, body: BatchRequest, projects: Store, exports: Jobs
) -> Batch:
    return batches.start(projects, Repository(projects, project_id), exports, body)


@router.get("/batches")
def export_history(
    project_id: UUID, projects: Store, offset: OFFSET = 0, limit: LIMIT = 10
) -> BatchPage:
    return batches.page(projects, Repository(projects, project_id), offset, limit)


@router.get("/batches/{batch_id}")
def batch_status(project_id: UUID, batch_id: UUID, projects: Store) -> Batch:
    return batches.get(projects, Repository(projects, project_id), batch_id)


@router.post("/batches/{batch_id}/cancel")
def cancel_batch(
    project_id: UUID, batch_id: UUID, body: BatchControl, projects: Store, exports: Jobs
) -> Batch:
    return batches.cancel(
        Repository(projects, project_id), exports, batch_id, body.project_id
    )


@router.post("/batches/{batch_id}/retry")
def retry_batch(
    project_id: UUID, batch_id: UUID, body: BatchControl, projects: Store, exports: Jobs
) -> Batch:
    return batches.retry(
        projects, Repository(projects, project_id), exports, batch_id, body.project_id
    )


@router.get("/batches/{batch_id}/{short_id}/{kind}")
def batch_download(
    project_id: UUID,
    batch_id: UUID,
    short_id: UUID,
    kind: Literal["video", "thumbnail"],
    projects: Store,
) -> FileResponse:
    thumbnail = kind == "thumbnail"
    path, name = batches.video(
        projects, Repository(projects, project_id), batch_id, short_id, thumbnail
    )
    return FileResponse(
        path,
        filename=re.sub(r"[\\/\x00-\x1f]", "_", name)
        + (".jpg" if thumbnail else ".mp4"),
        media_type="image/jpeg" if thumbnail else "video/mp4",
        content_disposition_type="inline",
    )


class Metadata(RevisionRequest):
    title: Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[^<>]+$")]
    description: Annotated[str, Field(max_length=500, pattern=r"^[^<>]*$")]


class Thumbnail(RevisionRequest):
    thumbnail_us: Timestamp


class PrivateUpload(Metadata):
    confirm_private_upload: Literal[True]


def _approved(db, projects, short_id, revision):
    short = _short(db, short_id)
    if short.review != "approved" or short.revision != revision:
        raise InvalidEdit("Approve this revision before preparing a YouTube upload.")
    return short, projects.export_snapshot(short_id, revision)


@router.put("/shorts/{short_id}/metadata")
def save_metadata(
    project_id: UUID, short_id: UUID, body: Metadata, projects: Store
) -> Short:
    with Repository(projects, project_id).connect(write=True) as db:
        short, _ = _approved(db, projects, short_id, body.revision)
        if not body.title.strip():
            raise InvalidEdit("Enter a title.")
        return _save_short(
            db, short, title=body.title.strip(), description=body.description.strip()
        )


@router.put("/shorts/{short_id}/thumbnail")
def choose_thumbnail(
    project_id: UUID, short_id: UUID, body: Thumbnail, projects: Store
) -> Short:
    with Repository(projects, project_id).connect(write=True) as db:
        short, project = _approved(db, projects, short_id, body.revision)
        plan = build_plan(project)
        frame = int(body.thumbnail_us * plan.rate / 1_000_000)
        if not plan.segments or frame >= plan.segments[-1].end_frame:
            raise InvalidEdit("Choose a frame inside the short.")
        return _save_short(db, short, thumbnail_us=int(frame * 1_000_000 / plan.rate))


def _approved_video(projects, project_id, batch_id, short_id):
    repo = Repository(projects, project_id)
    batch = batches.get(projects, repo, batch_id)
    item = next((item for item in batch.items if item.project_id == short_id), None)
    if item is None:
        raise ExportNotFound("This short is not in the batch.")
    with repo.connect() as db:
        short, _ = _approved(db, projects, short_id, item.revision)
        if item.layout != short.layouts.get(item.format):
            raise InvalidEdit("Framing changed. Export this format again.")
    path, _ = batches.video(projects, repo, batch_id, short_id)
    return short, path


@router.get("/shorts/{short_id}/exports/{batch_id}/frame")
def thumbnail_frame(
    project_id: UUID, short_id: UUID, batch_id: UUID, projects: Store, exports: Jobs
) -> Response:
    short, path = _approved_video(projects, project_id, batch_id, short_id)
    if short.thumbnail_us is None:
        raise InvalidEdit("Choose a thumbnail frame first.")
    try:
        data = _video_thumbnail(
            path, media_fingerprint(path), exports.ffmpeg, short.thumbnail_us, True
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise InvalidEdit("Unable to extract that frame.") from error
    return Response(
        data, media_type="image/jpeg", headers={"Cache-Control": "no-store"}
    )


@router.post("/shorts/{short_id}/exports/{batch_id}/youtube")
def youtube_upload(
    project_id: UUID,
    short_id: UUID,
    batch_id: UUID,
    body: PrivateUpload,
    request: Request,
    projects: Store,
) -> dict[str, str]:
    if not editor_request(request):
        raise HTTPException(403, "Confirm a private upload in the local editor.")
    short, path = _approved_video(projects, project_id, batch_id, short_id)
    if (body.revision, body.title, body.description) != (
        short.revision,
        short.title,
        short.description,
    ):
        raise InvalidEdit("The draft changed. Check the metadata before uploading.")
    return {"id": upload_private(path, short.title, short.description)}


class DraftProposal(RevisionRequest):
    treatment: Treatment


class ApplyProposal(DraftProposal):
    preview_id: UUID


@router.post("/shorts/{short_id}/proposal", status_code=202)
def preview_proposal(
    project_id: UUID,
    short_id: UUID,
    body: DraftProposal,
    projects: Store,
    exports: Jobs,
) -> ExportStatus:
    with Repository(projects, project_id).connect() as db:
        short = _short(db, short_id)
    snapshot = projects.export_snapshot(short_id, body.revision)
    timeline = body.treatment.apply(snapshot)
    return exports.start(
        projects,
        short_id,
        body.revision,
        preview=True,
        preview_timeline=timeline,
        minimum_us=short.minimum_us,
        layout=output_layout("vertical", short.layouts.get("vertical")),
    )


@router.put("/shorts/{short_id}/proposal")
def apply_proposal(
    project_id: UUID,
    short_id: UUID,
    body: ApplyProposal,
    projects: Store,
    exports: Jobs,
    request: Request,
) -> Short:
    if not editor_request(request):
        raise InvalidEdit("Review and apply the proposal from the editor.")
    with Repository(projects, project_id).connect(write=True) as db:
        short = _short(db, short_id)
        preview = exports.get(short_id, body.preview_id)
        layout = output_layout("vertical", short.layouts.get("vertical"))

        def edit(project):
            timeline = body.treatment.apply(project)
            if (
                preview.status != "succeeded"
                or preview.revision != body.revision
                or preview.proposal != proposal_key(timeline, layout)
            ):
                raise InvalidEdit("Preview this exact change before applying it.")
            if short.minimum_us:
                check_footage(
                    build_plan(project.model_copy(update={"timeline": timeline}))
                )
            return timeline

        state = projects.edit_timeline(short_id, body.revision, edit)
        return _save_short(
            db,
            short,
            revision=state.revision,
            review="pending",
            proposal_revision=state.revision,
        )


@router.put("/shorts/{short_id}/undo")
def undo_proposal(
    project_id: UUID,
    short_id: UUID,
    body: RevisionRequest,
    projects: Store,
    request: Request,
) -> Short:
    if not editor_request(request):
        raise InvalidEdit("Undo the proposal from the editor.")
    with Repository(projects, project_id).connect(write=True) as db:
        short = _short(db, short_id)
        if body.revision != short.proposal_revision:
            raise InvalidEdit("The latest edit is no longer this proposal.")
        state = projects.edit_timeline(short_id, body.revision, "undo")
        return _save_short(
            db, short, revision=state.revision, review="pending", proposal_revision=None
        )

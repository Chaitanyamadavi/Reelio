import os
import re
from hashlib import sha256
from importlib.util import find_spec
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid5

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ValidationError

from reelio_clipping.analysis import AnalysisJobs, assets_for, store_input
from reelio_clipping.batches import BatchExports
from reelio_clipping.candidates import generate_candidates, mutate, page_candidates
from reelio_clipping.highlights import (
    distinct_picks,
    highlight_candidates,
    reaction_candidates,
)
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
    SegmentPage,
    Selection,
    Short,
    Style,
    TranscriptInput,
)
from reelio_clipping.production import STYLES, produce
from reelio_clipping.repository import Repository
from reelio_clipping.voice import VOICE_VERSION
from reelio_core.errors import ExportNotFound, InvalidEdit, MediaTooLarge, ProjectError
from reelio_core.models import MAX_TIMESTAMP_US
from reelio_core.store import media_fingerprint
from reelio_render.jobs import ExportStatus
from reelio_transcribe.jobs import runtime_signature
from reelio_transcribe.models import MODEL_DOWNLOAD_MB, TranscriptionOptions

from .editing import ExportRequest, Jobs, RevisionRequest
from .projects import Store, repository_root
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
    asset_id: UUID


@router.post("/highlights/analysis", status_code=202)
def analyze_highlights(
    project_id: UUID, body: HighlightSource, projects: Store
) -> AnalysisStatus:
    asset = _asset(projects, project_id, body.asset_id)
    if asset.kind != "video" or (asset.duration_us or 0) < 3_000_000:
        raise InvalidEdit("Choose one video at least three seconds long.")
    repo = Repository(projects, project_id)
    transcript = _saved_transcript(projects, project_id, asset, repo)
    options = TranscriptionOptions()
    speech = "none"
    if transcript:
        speech = "auto"
    elif asset.has_audio and find_spec("faster_whisper"):
        for model in MODEL_DOWNLOAD_MB:
            directory = analyses.cache / f"models--Systran--faster-whisper-{model}"
            if any((directory / "snapshots").glob("*/model.bin")):
                speech = "auto"
                options = TranscriptionOptions(model=model)
                break

    # A dedicated job keeps the manual workspace's candidates and edits intact.
    identity = media_fingerprint(projects.media_path(project_id, asset.id))
    key = sha256(
        f"shorts-v1:voice-{VOICE_VERSION}:{identity}:{speech}:{options.model}".encode()
    )
    if transcript:
        key.update(transcript.model_dump_json().encode())
    elif speech == "auto":
        key.update(runtime_signature(analyses.cache, options).encode())
    identifier = uuid5(asset.id, key.hexdigest())
    request = AnalysisRequest(
        asset_ids=(asset.id,),
        speech=speech,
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
    mode: Literal["auto", "voice_reactions"] = "auto"


@router.post("/analyses/{job_id}/highlights")
def rank_highlights(
    project_id: UUID, job_id: UUID, body: HighlightRank, projects: Store
) -> Candidates:
    repo, assets = _sources(projects, project_id, job_id)
    if len(assets) != 1 or repo.status(job_id).status != "succeeded":
        raise InvalidEdit("Finish analyzing one video before ranking Shorts.")
    pool = generate_candidates(
        repo,
        job_id,
        assets,
        CandidateRequest(revision=body.revision, duration_us=22_000_000, limit=40),
        generator=reaction_candidates
        if body.mode == "voice_reactions"
        else highlight_candidates,
    )
    picks = distinct_picks(
        item
        for item in pool.items
        if item.origin == "heuristic"
        and (body.mode == "auto" or "voice_impact" in item.components)
    )
    return Candidates(revision=pool.revision, items=tuple(picks))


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
            item.model_copy(
                update={"revision": snapshot.revision, "name": snapshot.project.name}
            )
        )
    return ShortPage(
        items=tuple(items), next_offset=offset + limit if len(rows) > limit else None
    )


@router.post("/shorts/{short_id}/preview", status_code=202)
def preview_short(
    project_id: UUID,
    short_id: UUID,
    body: ExportRequest,
    projects: Store,
    exports: Jobs,
) -> ExportStatus:
    with Repository(projects, project_id).connect() as db:
        if not db.execute(
            "SELECT 1 FROM shorts WHERE id=?", (str(short_id),)
        ).fetchone():
            raise ExportNotFound("Generated short not found.")
    return exports.start(
        projects, short_id, body.revision, mode=body.mode, preview=True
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

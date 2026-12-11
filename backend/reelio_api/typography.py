import os
from functools import partial
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from reelio_core.cut import TimelineState
from reelio_core.errors import EditConflict, InvalidEdit
from reelio_core.models import (
    MAX_TIMESTAMP_US,
    Colour,
    Duration,
    FontSize,
    Keywords,
    TextContent,
    TextElement,
    TextStyle,
    Timestamp,
    WordTiming,
)
from reelio_core.typography import (
    Preset,
    TextOccurrence,
    TypographyReceipt,
    add_text,
    caption_style,
    delete_text,
    edit_text,
    generate_captions,
    resolve_text,
)
from reelio_transcribe.jobs import TranscriptionJobs, TranscriptionStatus
from reelio_transcribe.models import (
    MODEL_DOWNLOAD_MB,
    Transcript,
    TranscriptionOptions,
    TranscriptPage,
)

from .editing import RevisionRequest
from .projects import Store, repository_root
from .security import editor_request

router = APIRouter(prefix="/api/projects/{project_id}", tags=["typography"])
catalog = APIRouter(prefix="/api/typography", tags=["typography"])
transcriptions = TranscriptionJobs(
    Path(repository_root, os.environ.get("REELIO_WHISPER_CACHE", "data/whisper")),
    os.environ.get("REELIO_FFMPEG", "ffmpeg"),
)


def get_transcription_jobs() -> TranscriptionJobs:
    return transcriptions


Jobs = Annotated[TranscriptionJobs, Depends(get_transcription_jobs)]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]
Limit = Annotated[int, Query(ge=1, le=100)]
QueryTime = Annotated[int | None, Query(ge=0, le=MAX_TIMESTAMP_US)]


class StartTranscription(TranscriptionOptions):
    asset_id: UUID


class TranscriptCorrection(RevisionRequest):
    text: TextContent


class NewText(RevisionRequest):
    text: TextContent
    start_us: Timestamp
    end_us: Duration
    style: TextStyle = TextStyle()
    words: tuple[WordTiming, ...] = ()


class TextCorrection(RevisionRequest):
    text: TextContent | None = None
    start_us: Timestamp | None = None
    end_us: Duration | None = None
    style: TextStyle | None = None


class StyleRequest(RevisionRequest):
    preset: Preset = "minimal"
    font_size: FontSize | None = None
    accent: Colour | None = None
    keywords: Keywords = ()


class CaptionRequest(StyleRequest):
    transcript_id: UUID
    transcript_revision: Timestamp | None = None
    replace: bool = False


class CueSpan(BaseModel):
    element_id: UUID
    clip_id: UUID | None
    start_us: int
    end_us: int


class TypographyPage(BaseModel):
    revision: int
    elements: tuple[TextElement, ...]
    spans: list[CueSpan]
    active: tuple[TextOccurrence, ...]
    next_offset: int | None = None


def receipt(state: TimelineState, element_id: UUID | None = None) -> TypographyReceipt:
    return TypographyReceipt(
        revision=state.revision,
        text_count=len(state.timeline.text),
        element_id=element_id,
    )


def page_transcript(
    transcript: Transcript,
    offset: int,
    limit: int,
    include_words: bool,
    start_us: int | None = None,
    end_us: int | None = None,
) -> TranscriptPage:
    if start_us is not None and end_us is not None and start_us >= end_us:
        raise InvalidEdit("The transcript filter end must be later than its start.")
    segments = [
        segment
        for segment in transcript.segments
        if (start_us is None or segment.end_us > start_us)
        and (end_us is None or segment.start_us < end_us)
    ]
    end = offset + limit
    selected = segments[offset:end]
    return TranscriptPage(
        id=transcript.id,
        asset_id=transcript.asset_id,
        model=transcript.model,
        language=transcript.language,
        revision=transcript.revision,
        segments=tuple(
            segment if include_words else segment.model_copy(update={"words": ()})
            for segment in selected
        ),
        next_offset=end if end < len(segments) else None,
    )


@catalog.get("/models")
def model_catalog() -> dict[str, int]:
    return MODEL_DOWNLOAD_MB


@router.post("/transcriptions", status_code=202)
def start_transcription(
    project_id: UUID,
    body: StartTranscription,
    store: Store,
    jobs: Jobs,
    request: Request,
) -> TranscriptionStatus:
    if body.allow_download and not editor_request(request):
        raise InvalidEdit("Approve model installation from the Reelio editor.")
    return jobs.start(
        store,
        project_id,
        body.asset_id,
        TranscriptionOptions.model_validate(body.model_dump(exclude={"asset_id"})),
    )


@router.get("/transcriptions")
@router.get("/transcriptions/{job_id}")
def transcription_status(
    project_id: UUID, jobs: Jobs, job_id: UUID | None = None
) -> TranscriptionStatus:
    return jobs.get(project_id, job_id)


@router.get("/transcripts/{transcript_id}")
def get_transcript(
    project_id: UUID,
    transcript_id: UUID,
    store: Store,
    jobs: Jobs,
    offset: Offset = 0,
    limit: Limit = 25,
    include_words: bool = False,
    start_us: QueryTime = None,
    end_us: QueryTime = None,
) -> TranscriptPage:
    return page_transcript(
        jobs.load(store, project_id, transcript_id),
        offset,
        limit,
        include_words,
        start_us,
        end_us,
    )


@router.patch("/transcripts/{transcript_id}/segments/{segment_id}")
def correct_transcript(
    project_id: UUID,
    transcript_id: UUID,
    segment_id: UUID,
    body: TranscriptCorrection,
    store: Store,
    jobs: Jobs,
    offset: Offset = 0,
    limit: Limit = 25,
) -> TranscriptPage:
    transcript = jobs.edit_segment(
        store, project_id, transcript_id, segment_id, body.revision, body.text
    )
    return page_transcript(transcript, offset, limit, False)


@router.get("/typography")
def get_typography(
    project_id: UUID,
    store: Store,
    offset: Offset = 0,
    limit: Limit = 25,
    at_us: QueryTime = None,
    include_spans: bool = True,
) -> TypographyPage:
    state = store.timeline_state(project_id)
    end = offset + limit
    selected = state.timeline.text[offset:end]
    ids = {item.id for item in selected}
    occurrences = (
        resolve_text(state.timeline) if include_spans or at_us is not None else ()
    )
    return TypographyPage(
        revision=state.revision,
        elements=selected,
        spans=[
            CueSpan(
                element_id=cue.element_id,
                clip_id=cue.clip_id,
                start_us=cue.start_us,
                end_us=cue.end_us,
            )
            for cue in occurrences
            if include_spans and cue.element_id in ids
        ],
        active=tuple(
            cue
            for cue in occurrences
            if at_us is not None and cue.start_us <= at_us < cue.end_us
        ),
        next_offset=end if end < len(state.timeline.text) else None,
    )


@router.post("/typography/generate")
def generate(
    project_id: UUID, body: CaptionRequest, store: Store, jobs: Jobs
) -> TypographyReceipt:
    transcript = jobs.load(store, project_id, body.transcript_id)
    if (
        body.transcript_revision is not None
        and body.transcript_revision != transcript.revision
    ):
        raise EditConflict(
            "The transcript changed. Reload it before generating captions."
        )
    style = caption_style(body.preset, body.font_size, body.accent, body.keywords)
    action = partial(
        generate_captions,
        asset_id=transcript.asset_id,
        segments=transcript.segments,
        style=style,
        replace=body.replace,
    )
    return receipt(store.edit_timeline(project_id, body.revision, action))


@router.post("/typography", status_code=201)
def create_text(project_id: UUID, body: NewText, store: Store) -> TypographyReceipt:
    try:
        element = TextElement(id=uuid4(), **body.model_dump(exclude={"revision"}))
    except ValueError as error:
        raise InvalidEdit("Invalid text timing, content, or style.") from error
    return receipt(
        store.edit_timeline(
            project_id, body.revision, partial(add_text, element=element)
        ),
        element.id,
    )


@router.patch("/typography/{element_id}")
def change_text(
    project_id: UUID, element_id: UUID, body: TextCorrection, store: Store
) -> TypographyReceipt:
    changes = {
        key: value for key, value in body if key != "revision" and value is not None
    }
    if not changes:
        raise InvalidEdit("Provide at least one text, timing, or style change.")
    action = partial(edit_text, element_id=element_id, changes=changes)
    return receipt(store.edit_timeline(project_id, body.revision, action), element_id)


@router.post("/typography/{element_id}/delete")
def remove_text(
    project_id: UUID, element_id: UUID, body: RevisionRequest, store: Store
) -> TypographyReceipt:
    return receipt(
        store.edit_timeline(
            project_id, body.revision, partial(delete_text, element_id=element_id)
        )
    )


@router.post("/typography/{element_id}/style")
def style_text(
    project_id: UUID, element_id: UUID, body: StyleRequest, store: Store
) -> TypographyReceipt:
    style = caption_style(body.preset, body.font_size, body.accent, body.keywords)
    action = partial(edit_text, element_id=element_id, changes={"style": style})
    return receipt(store.edit_timeline(project_id, body.revision, action), element_id)

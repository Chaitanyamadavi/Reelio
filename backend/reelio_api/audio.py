import os
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from fastapi.responses import Response
from pydantic import BaseModel

from reelio_core.audio import AudioOperation, apply_audio, source_length
from reelio_core.audio_models import SOUND_LENGTHS, AudioMix, Sound
from reelio_core.cut import TimelineState
from reelio_core.errors import InvalidEdit
from reelio_render.analysis import MAX_DURATION_US, Interval, analyze
from reelio_render.audio import sound_wave
from reelio_render.jobs import ExportStatus

from .editing import ExportRequest, Jobs, RevisionRequest
from .projects import Store

router = APIRouter(prefix="/api/projects/{project_id}/audio", tags=["audio"])
catalog = APIRouter(prefix="/api/audio", tags=["audio"])
AnalysisKind = Literal[
    "summary", "beats", "silence", "peaks", "transients", "activity", "waveform"
]
EventCount = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=10000)]


class AudioRequest(RevisionRequest):
    edit: AudioOperation


class AudioState(BaseModel):
    revision: int
    mix: AudioMix


class AnalysisPage(BaseModel):
    duration_us: int
    kind: AnalysisKind
    timestamps_us: list[int] | None = None
    intervals: list[Interval] | None = None
    waveform: list[int] | None = None
    next_offset: int | None = None
    truncated: bool = False


class SoundEffect(BaseModel):
    id: Sound
    duration_us: int


@catalog.get("/sounds")
def list_sounds() -> list[SoundEffect]:
    return [
        SoundEffect(id=name, duration_us=duration)
        for name, duration in SOUND_LENGTHS.items()
    ]


@catalog.get("/sounds/{sound}", response_class=Response)
def audition_sound(sound: Sound):
    with TemporaryDirectory(prefix="reelio-sound-") as directory:
        path = Path(directory) / "sound.wav"
        sound_wave(sound, path)
        return Response(
            path.read_bytes(),
            media_type="audio/wav",
            headers={"Cache-Control": "private, max-age=86400"},
        )


@router.get("")
def get_audio(project_id: UUID, store: Store) -> AudioState:
    state = store.timeline_state(project_id)
    return AudioState(revision=state.revision, mix=state.timeline.audio or AudioMix())


@router.post("/edits")
def edit_audio(project_id: UUID, body: AudioRequest, store: Store) -> TimelineState:
    return store.edit_timeline(
        project_id, body.revision, partial(apply_audio, command=body.edit)
    )


@router.post("/preview", status_code=202)
def preview_audio(
    project_id: UUID, body: ExportRequest, store: Store, exports: Jobs
) -> ExportStatus:
    return exports.start(
        store, project_id, body.revision, audio_preview=True, mode=body.mode
    )


@router.get("/analysis/{asset_id}", response_model_exclude_none=True)
def audio_analysis(
    project_id: UUID,
    asset_id: UUID,
    store: Store,
    kind: AnalysisKind = "summary",
    offset: Offset = 0,
    limit: EventCount = 50,
) -> AnalysisPage:
    duration = source_length(store.load(project_id), asset_id)
    if duration > MAX_DURATION_US:
        raise InvalidEdit("Audio analysis supports sources up to two hours.")
    path = store.media_path(project_id, asset_id)
    stat = path.stat()
    result = analyze(
        path,
        (stat.st_mtime_ns, stat.st_size),
        os.environ.get("REELIO_FFMPEG", "ffmpeg"),
    )
    events = {
        "summary": result.transients_us,
        "beats": result.beats_us,
        "peaks": result.peaks_us,
        "transients": result.transients_us,
        "silence": result.silence,
        "activity": result.activity,
        "waveform": [],
    }[kind]
    page = events[offset : offset + limit]
    return AnalysisPage(
        duration_us=result.duration_us,
        kind=kind,
        timestamps_us=page
        if kind in ("summary", "beats", "peaks", "transients")
        else None,
        intervals=page if kind in ("silence", "activity") else None,
        waveform=result.waveform if kind == "waveform" else None,
        next_offset=offset + limit if offset + limit < len(events) else None,
        truncated=result.truncated,
    )

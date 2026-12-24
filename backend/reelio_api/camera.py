import os
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from reelio_clipping.analysis import track_canvas
from reelio_core.camera import (
    DEFAULT_MOVEMENT,
    PRESETS,
    audio_accents,
    camera_target,
    movement,
    output_resolution,
    replace_camera,
)
from reelio_core.camera_models import (
    Aspect,
    CameraEffect,
    CameraKeyframe,
    Canvas,
    Ease,
    Framing,
    Margin,
    Preset,
    Primitive,
    Region,
    TrackingSettings,
    Transform,
    Unit,
)
from reelio_core.canvas import CanvasChange, canvas_edit
from reelio_core.cut import TimelineState
from reelio_core.errors import InvalidEdit
from reelio_core.models import Project, Timeline
from reelio_core.schema import Duration, Timestamp
from reelio_render.analysis import MAX_DURATION_US, analyze
from reelio_render.jobs import ExportStatus
from reelio_render.tracking import (
    Observation,
    TrackingJobs,
    TrackingRequest,
    TrackingStatus,
    tracking_effect,
)

from .editing import ExportRequest, Jobs, RevisionRequest
from .projects import Store

router = APIRouter(prefix="/api/projects/{project_id}/camera", tags=["camera"])
catalog = APIRouter(prefix="/api/camera", tags=["camera"])
tracker = TrackingJobs(os.environ.get("REELIO_FFMPEG", "ffmpeg"))

Keyframes = Annotated[tuple[CameraKeyframe, ...], Field(max_length=96)]
Pacing = Annotated[int, Field(strict=True, ge=600_000, le=30_000_000)]


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SetTransform(Command):
    operation: Literal["set_transform"]
    effect: CameraEffect


class SetKeyframes(Command):
    operation: Literal["keyframes"]
    clip_id: UUID
    points: Keyframes
    append: bool = False


class DeleteEffect(Command):
    operation: Literal["delete_effect"]
    clip_id: UUID


class SetAspect(Command):
    operation: Literal["aspect"]
    aspect: Aspect | None


class MovementOptions(Command):
    intensity: Unit = 0.4
    duration_us: Duration | None = None
    easing: Ease = "ease_in_out"
    start_us: Timestamp | None = None
    framing: Framing = "center"


class MoveCamera(MovementOptions):
    operation: Literal["movement"]
    clip_id: UUID
    primitive: Primitive


class TrackCamera(Command):
    operation: Literal["track_subject"]
    clip_id: UUID
    tracking: TrackingSettings
    intensity: Unit = 0.25
    safe_margin: Margin = 0.1


class Reframe(Command):
    operation: Literal["reframe"]
    clip_id: UUID
    aspect: Aspect
    framing: Framing = "center"
    region: Region | None = None
    tracking: TrackingSettings | None = None
    safe_margin: Margin = 0.1


class BeatCamera(Command):
    operation: Literal["audio_sync"]
    clip_id: UUID
    signal: Literal["beats", "transients", "activity"] = "beats"
    intensity: Unit = 0.4
    spacing_us: Pacing = 1_800_000
    primitive: Literal["punch-in", "impact-shake", "focus-shift"] = "punch-in"


class PresetOptions(MovementOptions):
    preset: Preset
    pacing_us: Pacing = 1_800_000
    aspect: Aspect | None = None
    tracking: TrackingSettings | None = None


class ApplyPreset(PresetOptions):
    operation: Literal["preset"]
    clip_id: UUID


class SetCanvas(Command):
    operation: Literal["canvas"] = "canvas"
    change: CanvasChange


CameraOperation = Annotated[
    SetCanvas
    | SetTransform
    | SetKeyframes
    | DeleteEffect
    | SetAspect
    | MoveCamera
    | TrackCamera
    | Reframe
    | BeatCamera
    | ApplyPreset,
    Field(discriminator="operation"),
]


class CameraRequest(RevisionRequest):
    edit: CameraOperation


class TrackingPage(BaseModel):
    job_id: UUID
    subject_id: int
    observations: list[Observation]
    next_offset: int | None = None


class PresetEntry(BaseModel):
    id: Preset
    description: str


def _track(
    project: Project, command: TrackCamera | Reframe, settings: TrackingSettings
) -> CameraEffect:
    clip, asset = camera_target(project, command.clip_id)
    job, samples = tracker.observations(
        project.id, settings.analysis_id, settings.subject_id
    )
    if job.asset_id != asset.id or not (
        job.start_us < clip.source_end_us and clip.source_start_us < job.end_us
    ):
        raise InvalidEdit(
            "Choose tracking data for the selected clip's source and time range."
        )
    if not asset.resolution:
        raise InvalidEdit("The tracked source has no usable resolution.")
    aspect = (
        command.aspect
        if isinstance(command, Reframe)
        else project.timeline.output_aspect_ratio
    )
    resolution = output_resolution(project.settings.resolution, aspect)
    intensity = command.intensity if isinstance(command, TrackCamera) else 0
    return tracking_effect(
        clip,
        asset,
        resolution,
        job,
        samples,
        settings,
        zoom=1 + intensity * 0.6,
        safe_margin=command.safe_margin,
    )


def _sync(
    project: Project, command: BeatCamera, media_path: Path | None
) -> CameraEffect:
    clip, asset = camera_target(project, command.clip_id)
    if not asset.has_audio or media_path is None:
        raise InvalidEdit("Audio-synchronized camera effects require source audio.")
    if (asset.duration_us or 0) > MAX_DURATION_US:
        raise InvalidEdit("Choose a source up to two hours for audio synchronization.")
    stat = media_path.stat()
    analysis = analyze(
        media_path,
        (stat.st_mtime_ns, stat.st_size),
        os.environ.get("REELIO_FFMPEG", "ffmpeg"),
    )
    events = {
        "beats": analysis.beats_us,
        "transients": analysis.transients_us,
        "activity": [interval.start_us for interval in analysis.activity],
    }[command.signal]
    effect = audio_accents(
        clip,
        events,
        spacing_us=command.spacing_us,
        intensity=command.intensity,
        primitive=command.primitive,
    )
    if len(effect.keyframes) <= 1:
        raise InvalidEdit(
            "No usable audio events were found in this clip. Try transients or a manual movement."
        )
    return effect


def preset_timeline(
    project: Project,
    clip_id: UUID,
    options: PresetOptions,
    media_path: Path | None = None,
) -> Timeline:
    clip, asset = camera_target(project, clip_id)
    aspect = options.aspect or (
        "9:16"
        if options.preset == "vertical-shorts"
        else project.timeline.output_aspect_ratio
    )
    if aspect != project.timeline.output_aspect_ratio:
        project = project.model_copy(
            update={"timeline": aspect_edit(project.timeline, aspect)}
        )
    if options.tracking:
        command = TrackCamera(
            operation="track_subject",
            clip_id=clip_id,
            tracking=options.tracking,
            intensity=options.intensity,
        )
        effect = _track(project, command, options.tracking)
    elif options.preset == "vertical-shorts":
        effect = CameraEffect(
            clip_id=clip_id,
            start_us=clip.source_start_us,
            end_us=clip.source_end_us,
            framing=options.framing,
        )
    elif options.preset == "beat-synced-montage":
        effect = _sync(
            project,
            BeatCamera(
                operation="audio_sync",
                clip_id=clip_id,
                intensity=options.intensity,
                spacing_us=options.pacing_us,
                primitive="impact-shake",
            ),
            media_path,
        )
    elif options.preset == "dynamic-podcast" and asset.has_audio and media_path:
        try:
            effect = _sync(
                project,
                BeatCamera(
                    operation="audio_sync",
                    clip_id=clip_id,
                    intensity=options.intensity,
                    spacing_us=options.pacing_us,
                    signal="activity",
                ),
                media_path,
            )
        except InvalidEdit:
            effect = movement(
                clip,
                "punch-in",
                intensity=options.intensity,
                duration_us=options.duration_us,
                easing=options.easing,
                start_us=options.start_us,
                framing=options.framing,
            )
    else:
        effect = movement(
            clip,
            DEFAULT_MOVEMENT[options.preset],
            intensity=options.intensity,
            duration_us=options.duration_us,
            easing=options.easing,
            framing=options.framing,
            start_us=options.start_us,
        )
    return replace_camera(project, effect)


def aspect_edit(timeline, aspect):
    # Legacy camera presets should adjust an explicit canvas without
    # losing its fit or manual transform.
    previous = timeline.canvas
    canvas = (
        Canvas(aspect=aspect, edge=previous.edge, framing=previous.framing)
        if previous and aspect
        else None
    )
    return timeline.model_copy(update={"output_aspect_ratio": aspect, "canvas": canvas})


def edit_camera(
    project: Project, command: CameraOperation, media_path: Path | None = None
) -> Timeline:
    timeline = project.timeline
    match command:
        case SetCanvas():
            return canvas_edit(project, command.change)
        case SetAspect():
            return aspect_edit(timeline, command.aspect)
        case SetTransform():
            return replace_camera(project, command.effect)
        case DeleteEffect():
            return timeline.model_copy(
                update={
                    "camera": tuple(
                        item
                        for item in timeline.camera
                        if item.clip_id != command.clip_id
                    )
                }
            )
        case SetKeyframes():
            existing = next(
                (item for item in timeline.camera if item.clip_id == command.clip_id),
                None,
            )
            if not existing:
                raise InvalidEdit("Add a camera effect before editing keyframes.")
            points = (
                (*existing.keyframes, *command.points)
                if command.append
                else command.points
            )
            updated = CameraEffect.model_validate(
                {
                    **dict(existing),
                    "keyframes": tuple(
                        sorted(points, key=lambda point: point.offset_us)
                    ),
                }
            )
            return replace_camera(project, updated)
        case MoveCamera():
            clip, _ = camera_target(project, command.clip_id)
            effect = movement(
                clip,
                command.primitive,
                intensity=command.intensity,
                duration_us=command.duration_us,
                easing=command.easing,
                framing=command.framing,
                start_us=command.start_us,
            )
        case TrackCamera():
            effect = _track(project, command, command.tracking)
        case Reframe():
            clip, _ = camera_target(project, command.clip_id)
            if command.framing == "manual" and not command.region:
                raise InvalidEdit("Choose a manual source crop.")
            if command.tracking and command.framing in ("face", "subject"):
                effect = _track(project, command, command.tracking)
            else:
                effect = CameraEffect(
                    clip_id=clip.id,
                    start_us=clip.source_start_us,
                    end_us=clip.source_end_us,
                    framing=command.framing,
                    region=command.region or Region(),
                    transform=Transform(),
                    safe_margin=command.safe_margin,
                )
            project = project.model_copy(
                update={"timeline": aspect_edit(timeline, command.aspect)}
            )
        case BeatCamera():
            effect = _sync(project, command, media_path)
        case ApplyPreset():
            return preset_timeline(project, command.clip_id, command, media_path)
    return replace_camera(project, effect)


@catalog.get("/presets")
def list_presets() -> list[PresetEntry]:
    return [PresetEntry(id=key, description=value) for key, value in PRESETS.items()]


@router.post("/edits")
def apply_edit(project_id: UUID, body: CameraRequest, store: Store) -> TimelineState:
    project = store.export_snapshot(project_id, body.revision)
    command = body.edit
    path = None
    if isinstance(command, BeatCamera) or (
        isinstance(command, ApplyPreset)
        and command.preset in ("beat-synced-montage", "dynamic-podcast")
    ):
        _, asset = camera_target(project, command.clip_id)
        path = store.media_path(project_id, asset.id)
    try:
        timeline = edit_camera(project, command, path)
        if isinstance(command, SetCanvas):
            timeline = track_canvas(
                project, timeline, store, os.environ.get("REELIO_FFMPEG", "ffmpeg")
            )
            Project.model_validate({**dict(project), "timeline": timeline})
    except ValidationError as error:
        raise InvalidEdit(
            error.errors()[0]["msg"].removeprefix("Value error, ")
        ) from error
    return store.edit_timeline(project_id, body.revision, lambda _: timeline)


@router.get("")
def read_camera(project_id: UUID, store: Store) -> TimelineState:
    return store.timeline_state(project_id)


@router.post("/tracking", status_code=202)
def start_tracking(
    project_id: UUID, body: TrackingRequest, store: Store
) -> TrackingStatus:
    return tracker.start(store, project_id, body)


@router.get("/tracking/{job_id}")
def get_tracking(project_id: UUID, job_id: UUID) -> TrackingStatus:
    return tracker.get(project_id, job_id)


@router.post("/tracking/{job_id}/cancel")
def cancel_tracking(project_id: UUID, job_id: UUID) -> TrackingStatus:
    return tracker.cancel(project_id, job_id)


@router.get("/tracking/{job_id}/subjects/{subject}")
def tracking_page(
    project_id: UUID,
    job_id: UUID,
    subject: int,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> TrackingPage:
    _, observations = tracker.observations(project_id, job_id, subject)
    return TrackingPage(
        job_id=job_id,
        subject_id=subject,
        observations=list(observations[offset : offset + limit]),
        next_offset=offset + limit if offset + limit < len(observations) else None,
    )


@router.post("/preview", status_code=202)
def preview_camera(
    project_id: UUID, body: ExportRequest, store: Store, exports: Jobs
) -> ExportStatus:
    return exports.start(store, project_id, body.revision, preview=True, mode=body.mode)

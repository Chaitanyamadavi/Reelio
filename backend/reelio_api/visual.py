import os
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Event, Lock, Thread
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from reelio_core.camera import camera_target
from reelio_core.cut import TimelineState
from reelio_core.errors import EditConflict, ExportNotFound, InvalidEdit
from reelio_core.models import Project, Timeline
from reelio_core.resources import heavy_work
from reelio_core.schema import Colour, Duration, Timestamp
from reelio_core.visual import (
    COLOR_PRESETS,
    MAX_LUT_BYTES,
    VISUAL_PRESETS,
    color_preset,
    parse_cube,
)
from reelio_core.visual_models import (
    BACKGROUND_PRESETS,
    BackgroundPreset,
    ColorControls,
    ColorPreset,
    Digest,
    ElementDepth,
    Grade,
    Unit,
    VideoBackground,
    VisualEffect,
    VisualMask,
    VisualPreset,
    VisualSettings,
)
from reelio_render.control import Mode, RenderCancelled, RenderControl, render_control
from reelio_render.errors import RenderFailed
from reelio_render.jobs import ExportStatus
from reelio_render.segmentation import (
    EDGES,
    MODEL_BYTES,
    MODEL_URL,
    model_available,
    prepare_mask,
    sample_png,
)
from reelio_render.visual_analysis import VisualAnalysis, sample_visuals

from .editing import ExportRequest, Jobs, RevisionRequest
from .projects import Store

router = APIRouter(prefix="/api/projects/{project_id}/visual", tags=["visual"])
catalog = APIRouter(prefix="/api/visual", tags=["visual"])


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GradeEdit(Command):
    operation: Literal["grade"]
    clip_id: UUID | None = None
    controls: ColorControls | None = None
    preset: ColorPreset | None = None
    intensity: Unit = 1


class AutoGrade(Command):
    operation: Literal["auto_correct"]
    clip_id: UUID
    mode: Mode = "eco"


class LutEdit(Command):
    operation: Literal["lut"]
    clip_id: UUID | None = None
    digest: Digest | None = None
    intensity: Unit = 1


class SetEffect(Command):
    operation: Literal["add_effect", "edit_effect"]
    effect: VisualEffect


class DeleteEffect(Command):
    operation: Literal["delete_effect"]
    effect_id: UUID


class MaskEdit(Command):
    operation: Literal["mask"]
    mask: VisualMask


class BackgroundEdit(Command):
    operation: Literal["background"]
    clip_id: UUID
    color: Colour | None = None
    image_id: UUID | None = None


class DepthEdit(Command):
    operation: Literal["depth"]
    element: ElementDepth
    behind: bool = True


class PresetEdit(Command):
    operation: Literal["preset"]
    clip_id: UUID
    preset: VisualPreset
    intensity: Unit = 0.45
    mask: VisualMask | None = None
    element: ElementDepth | None = None
    duration_us: Duration | None = None


class VideoBackgroundEdit(Command):
    operation: Literal["video_background"] = "video_background"
    preset: BackgroundPreset | None = None
    settings: VideoBackground | None = None
    remove: bool = False


@catalog.get("/backgrounds")
def backgrounds() -> dict[str, VideoBackground]:
    return BACKGROUND_PRESETS


VisualEdit = Annotated[
    GradeEdit
    | AutoGrade
    | LutEdit
    | SetEffect
    | DeleteEffect
    | MaskEdit
    | BackgroundEdit
    | VideoBackgroundEdit
    | DepthEdit
    | PresetEdit,
    Field(discriminator="operation"),
]


class EditRequest(RevisionRequest):
    edit: VisualEdit


class LutReceipt(BaseModel):
    digest: Digest
    size: int


class CatalogEntry(BaseModel):
    id: str
    controls: ColorControls | None = None
    effects: tuple[str, ...] = ()


class SegmentationModel(BaseModel):
    id: str = "mediapipe-selfie-landscape"
    license: str = "Apache-2.0"
    bytes: int = MODEL_BYTES
    width: int = 256
    height: int = 144
    inference_threads: int = 1
    longest_edges: dict[str, int] = EDGES
    max_samples: int = 480
    available: bool
    download_url: str = MODEL_URL


class SegmentRequest(RevisionRequest):
    mask: VisualMask
    mode: Mode = "eco"


class SegmentStatus(BaseModel):
    id: UUID
    clip_id: UUID
    revision: Timestamp
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"] = "queued"
    progress: int = 0
    cached: bool = False
    samples: int = 0
    low_confidence_samples: int = 0
    error: str | None = None


def settings_of(project: Project) -> VisualSettings:
    return project.timeline.visual or VisualSettings()


def _assign(visual, group, field, target, value):
    entries = tuple(
        item for item in getattr(visual, group) if getattr(item, field) != target
    )
    return visual.model_copy(
        update={group: entries + ((value,) if value is not None else ())}
    )


def preset_settings(
    project: Project, visual: VisualSettings, command: PresetEdit
) -> VisualSettings:
    clip, _ = camera_target(project, command.clip_id)
    color, effects = VISUAL_PRESETS[command.preset]
    if color is not None:
        existing = next(
            (item for item in visual.grades if item.clip_id == clip.id),
            Grade(clip_id=clip.id),
        )
        visual = _assign(
            visual,
            "grades",
            "clip_id",
            clip.id,
            existing.model_copy(
                update={
                    "controls": color_preset(color, command.intensity),
                }
            ),
        )
    if command.mask:
        if command.mask.clip_id != clip.id:
            raise InvalidEdit("Select a mask for the same clip as the preset.")
        visual = _assign(visual, "masks", "clip_id", clip.id, command.mask)
    generated = []
    for layer, kind in enumerate(effects):
        generated.append(
            VisualEffect(
                clip_id=clip.id,
                kind=kind,
                intensity=command.intensity * 0.62,
                layer=layer,
                start_us=clip.source_start_us,
                end_us=min(
                    clip.source_end_us,
                    clip.source_start_us
                    + (
                        command.duration_us or clip.source_end_us - clip.source_start_us
                    ),
                ),
            )
        )
    if generated:
        visual = visual.model_copy(update={"effects": (*visual.effects, *generated)})
    if command.preset == "behind-subject-typography":
        if command.element is None:
            raise InvalidEdit(
                "Choose a text or motion element to place behind the subject."
            )
        entries = tuple(item for item in visual.behind if item != command.element)
        visual = visual.model_copy(update={"behind": (*entries, command.element)})
    return visual


def visual_timeline(project: Project, visual: VisualSettings) -> Timeline:
    try:
        visual = VisualSettings.model_validate(dict(visual))
        stored = (
            visual
            if any((visual.grades, visual.effects, visual.masks, visual.behind))
            else None
        )
        timeline = Timeline.model_validate({**dict(project.timeline), "visual": stored})
        Project.model_validate({**dict(project), "timeline": timeline})
        return timeline
    except ValidationError as error:
        raise InvalidEdit(
            error.errors()[0]["msg"].removeprefix("Value error, ")
        ) from error


def edit_visual(project: Project, command: VisualEdit, store: Store) -> Timeline:
    visual = settings_of(project)
    match command:
        case VideoBackgroundEdit():
            if command.remove:
                if command.preset or command.settings:
                    raise InvalidEdit(
                        "Remove the background separately from applying settings."
                    )
                value = None
            else:
                base = (
                    BACKGROUND_PRESETS[command.preset]
                    if command.preset
                    else project.timeline.background or VideoBackground()
                )
                updates = (
                    command.settings.model_dump(exclude_unset=True)
                    if command.settings
                    else {}
                )
                if (
                    "mode" in updates
                    and "asset_id" not in updates
                    and updates["mode"] != base.mode
                ):
                    updates["asset_id"] = None
                value = VideoBackground.model_validate({**dict(base), **updates})
            timeline = project.timeline.model_copy(update={"background": value})
            Project.model_validate({**dict(project), "timeline": timeline})
            return timeline
        case GradeEdit() | AutoGrade() | LutEdit():
            clip_id = command.clip_id
            if clip_id is not None:
                clip, asset = camera_target(project, clip_id)
            existing = next(
                (item for item in visual.grades if item.clip_id == clip_id),
                Grade(clip_id=clip_id),
            )
            if isinstance(command, LutEdit):
                if command.digest:
                    path = store.visual_directory(project.id) / f"{command.digest}.cube"
                    if not path.is_file() or path.is_symlink():
                        raise InvalidEdit("Import the selected LUT before applying it.")
                existing = existing.model_copy(
                    update={"lut": command.digest, "lut_intensity": command.intensity}
                )
            elif isinstance(command, AutoGrade):
                analysis = sample_visuals(
                    store.media_path(project.id, asset.id),
                    clip.source_start_us,
                    clip.source_end_us,
                    command.mode,
                )
                existing = existing.model_copy(update={"controls": analysis.suggested})
            else:
                if command.controls is not None and command.preset is not None:
                    raise InvalidEdit("Choose either manual controls or a preset.")
                controls = command.controls or (
                    color_preset(command.preset, command.intensity)
                    if command.preset
                    else ColorControls()
                )
                existing = existing.model_copy(update={"controls": controls})
            visual = _assign(
                visual,
                "grades",
                "clip_id",
                clip_id,
                existing
                if existing.lut or existing.controls != ColorControls()
                else None,
            )
        case SetEffect() | DeleteEffect():
            target = (
                command.effect_id
                if isinstance(command, DeleteEffect)
                else command.effect.id
            )
            exists = any(item.id == target for item in visual.effects)
            if isinstance(command, SetEffect):
                if exists != (command.operation == "edit_effect"):
                    raise InvalidEdit(
                        "Choose an existing effect for editing or a new ID for addition."
                    )
                effect = command.effect
            else:
                if not exists:
                    raise InvalidEdit("The visual effect does not exist.")
                effect = None
            visual = _assign(visual, "effects", "id", target, effect)
        case MaskEdit():
            visual = _assign(
                visual, "masks", "clip_id", command.mask.clip_id, command.mask
            )
        case BackgroundEdit():
            mask = next(
                (item for item in visual.masks if item.clip_id == command.clip_id), None
            )
            if not mask:
                raise InvalidEdit(
                    "Configure the foreground mask before replacing the background."
                )
            replacement = VisualMask.model_validate(
                {
                    **dict(mask),
                    "background_color": command.color,
                    "background_asset_id": command.image_id,
                }
            )
            visual = _assign(visual, "masks", "clip_id", command.clip_id, replacement)
        case DepthEdit():
            behind = tuple(item for item in visual.behind if item != command.element)
            visual = visual.model_copy(
                update={
                    "behind": (*behind, command.element) if command.behind else behind
                }
            )
        case PresetEdit():
            visual = preset_settings(project, visual, command)
    return visual_timeline(project, visual)


@catalog.get("/colors")
def colors() -> list[CatalogEntry]:
    return [
        CatalogEntry(id=name, controls=color_preset(name, 1)) for name in COLOR_PRESETS
    ]


@catalog.get("/presets")
def presets() -> list[CatalogEntry]:
    return [
        CatalogEntry(
            id=name, controls=color_preset(color, 1) if color else None, effects=effects
        )
        for name, (color, effects) in VISUAL_PRESETS.items()
    ]


@catalog.get("/model")
def segmentation_model() -> SegmentationModel:
    return SegmentationModel(available=model_available())


@router.get("/analysis/{clip_id}")
def analyze_visuals(
    project_id: UUID, clip_id: UUID, store: Store, mode: Mode = "eco"
) -> VisualAnalysis:
    clip, asset = camera_target(store.load(project_id), clip_id)
    return sample_visuals(
        store.media_path(project_id, asset.id),
        clip.source_start_us,
        clip.source_end_us,
        mode,
    )


@router.get("")
def get_visual(project_id: UUID, store: Store) -> TimelineState:
    return store.timeline_state(project_id)


@router.post("/luts", status_code=201)
async def import_lut(project_id: UUID, request: Request, store: Store) -> LutReceipt:
    store.load(project_id)
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_LUT_BYTES:
            raise InvalidEdit("A .cube file must be at most 3 MiB.")
        raw.extend(chunk)
    lut = parse_cube(bytes(raw))
    directory = store.visual_directory(project_id)
    directory.mkdir(exist_ok=True)
    target = directory / f"{lut.digest}.cube"
    if target.is_symlink():
        raise InvalidEdit("The imported LUT location is invalid.")
    staged = None
    try:
        with NamedTemporaryFile(dir=directory, delete=False) as file:
            from pathlib import Path

            staged = Path(file.name)
            file.write(lut.serialize())
        staged.replace(target)
    finally:
        if staged:
            staged.unlink(missing_ok=True)
    return LutReceipt(digest=lut.digest, size=lut.size)


@router.post("/edits")
def apply_edit(project_id: UUID, request: EditRequest, store: Store) -> TimelineState:
    project = store.export_snapshot(project_id, request.revision)
    try:
        timeline = edit_visual(project, request.edit, store)
    except ValidationError as error:
        raise InvalidEdit(
            error.errors()[0]["msg"].removeprefix("Value error, ")
        ) from error
    return store.edit_timeline(project_id, request.revision, lambda _: timeline)


class VisualPreview(ExportRequest):
    baseline: bool = False


@router.post("/preview", status_code=202)
def preview_visual(
    project_id: UUID, request: VisualPreview, store: Store, exports: Jobs
) -> ExportStatus:
    return exports.start(
        store,
        project_id,
        request.revision,
        mode=request.mode,
        preview=True,
        visual_baseline=request.baseline,
    )


class SegmentationJobs:
    def __init__(self):
        self.lock = Lock()
        self.jobs = {}
        self.active = None

    def start(self, store, project_id, request):
        project = store.export_snapshot(project_id, request.revision)
        clip, asset = camera_target(project, request.mask.clip_id)
        path = store.media_path(project_id, asset.id)
        cache = store.visual_directory(project_id)
        if request.mask.kind == "person" and not model_available():
            raise InvalidEdit(
                "Install the optional visual runtime and explicitly provision the person model."
            )
        with self.lock:
            if not heavy_work.acquire(blocking=False):
                raise EditConflict(
                    "Reelio is processing media. Retry when the current job finishes."
                )
            job = SegmentStatus(id=uuid4(), clip_id=clip.id, revision=request.revision)
            cancel = Event()
            self.jobs[job.id] = (project_id, job, None)
            while len(self.jobs) > 24:
                del self.jobs[next(iter(self.jobs))]
            worker = Thread(
                target=self._run,
                args=(project_id, job, request, cancel, clip, asset, path, cache),
                daemon=True,
            )
            self.active = job.id, cancel, worker
            try:
                worker.start()
            except RuntimeError:
                self.active = None
                del self.jobs[job.id]
                heavy_work.release()
                raise
        return job

    def _run(self, project_id, job, request, cancel, clip, asset, path, cache):
        token = render_control.set(RenderControl(request.mode, cancel))
        png = None

        def update(**changes):
            nonlocal job
            with self.lock:
                job = job.model_copy(update=changes)
                self.jobs[job.id] = (project_id, job, png)

        try:
            update(status="running")
            with TemporaryDirectory(prefix="reelio-segmentation-") as temporary:
                from pathlib import Path

                result = prepare_mask(
                    request.mask,
                    asset,
                    path,
                    Path(temporary),
                    cache,
                    clip.source_start_us,
                    clip.source_end_us,
                    request.mode,
                    os.getenv("REELIO_FFMPEG", "ffmpeg"),
                    lambda _, percent: update(progress=percent),
                )
            if cancel.is_set():
                raise RenderCancelled("Segmentation was cancelled.")
            png = sample_png(result)
            update(
                status="succeeded",
                progress=100,
                cached=result.cached,
                samples=result.frames,
                low_confidence_samples=result.misses,
            )
        except RenderCancelled:
            update(status="cancelled")
        except (RenderFailed, OSError, ValueError, RuntimeError) as error:
            update(status="failed", error=str(error))
        finally:
            render_control.reset(token)
            with self.lock:
                self.active = None
                heavy_work.release()

    def get(self, project_id, job_id):
        with self.lock:
            result = self.jobs.get(job_id)
            if not result or result[0] != project_id:
                raise ExportNotFound("The segmentation job was not found.")
            return result[1:]

    def cancel(self, project_id, job_id):
        status, _ = self.get(project_id, job_id)
        with self.lock:
            if self.active and self.active[0] == job_id:
                self.active[1].set()
        return status

    def shutdown(self):
        with self.lock:
            active = self.active
            if active:
                active[1].set()
        if active:
            active[2].join(5)


segmenter = SegmentationJobs()


@router.post("/segmentation", status_code=202)
def segment_subject(
    project_id: UUID, request: SegmentRequest, store: Store
) -> SegmentStatus:
    return segmenter.start(store, project_id, request)


@router.get("/segmentation/{job_id}")
def segmentation_status(project_id: UUID, job_id: UUID) -> SegmentStatus:
    return segmenter.get(project_id, job_id)[0]


@router.post("/segmentation/{job_id}/cancel")
def cancel_segmentation(project_id: UUID, job_id: UUID) -> SegmentStatus:
    return segmenter.cancel(project_id, job_id)


@router.get("/segmentation/{job_id}/mask")
def segmentation_preview(project_id: UUID, job_id: UUID) -> Response:
    _, png = segmenter.get(project_id, job_id)
    if png is None:
        raise InvalidEdit("A completed segmentation job is required for mask preview.")
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})

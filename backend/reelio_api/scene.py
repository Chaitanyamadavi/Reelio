import os
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request
from pydantic import BaseModel, Field, ValidationError

from reelio_capture.jobs import CaptureJobs
from reelio_core.capture import CaptureKind, CaptureRequest, CaptureStatus
from reelio_core.cut import TimelineState
from reelio_core.errors import ExportNotFound, InvalidEdit
from reelio_core.models import Project
from reelio_core.scene import SKILLS, TEMPLATES, SceneEdit, edit_scenes
from reelio_core.scene_models import Brand, Scene, Storyboard
from reelio_core.schema import Timestamp
from reelio_render.jobs import ExportStatus

from .editing import ExportRequest, Jobs, RevisionRequest
from .projects import Store
from .security import editor_request

router = APIRouter(prefix="/api/projects/{project_id}/scenes", tags=["scenes"])
catalog = APIRouter(prefix="/api/scenes", tags=["scenes"])
captures = CaptureJobs(os.environ.get("REELIO_FFMPEG", "ffmpeg"))


class SceneRequest(RevisionRequest):
    edit: (
        SceneEdit | Annotated[tuple[SceneEdit, ...], Field(min_length=1, max_length=50)]
    )


class SceneItem(BaseModel):
    id: UUID
    name: str
    start_us: Timestamp
    duration_us: Timestamp
    layer_count: int


class ScenePage(BaseModel):
    revision: Timestamp
    scenes: tuple[SceneItem, ...]
    next_offset: int | None = None


class SceneCatalog(BaseModel):
    templates: tuple[str, ...]
    skills: tuple[str, ...]


class ScenePlanning(BaseModel):
    revision: Timestamp
    storyboard: Storyboard | None
    brand: Brand | None


class Receipt(BaseModel):
    revision: Timestamp
    scene_ids: tuple[UUID, ...]
    can_undo: bool


class ScenePreview(ExportRequest):
    scene_id: UUID | None = None


class Approval(BaseModel):
    approval_id: UUID


class StartCapture(Approval):
    kind: CaptureKind | None = None


def _apply(project: Project, edit):
    try:
        timeline = edit_scenes(project, edit)
        Project.model_validate({**dict(project), "timeline": timeline})
        return timeline
    except ValidationError as error:
        raise InvalidEdit(
            error.errors()[0]["msg"].removeprefix("Value error, ")
        ) from error


def commit_scene_edit(
    project_id: UUID, body: SceneRequest, projects: Store
) -> TimelineState:
    return projects.edit_timeline(
        project_id, body.revision, lambda current: _apply(current, body.edit)
    )


@catalog.get("")
def scene_catalog() -> SceneCatalog:
    return SceneCatalog(templates=TEMPLATES, skills=SKILLS)


@router.get("")
def list_scenes(
    project_id: UUID,
    projects: Store,
    offset: Annotated[int, Query(ge=0, le=60)] = 0,
    limit: Annotated[int, Query(ge=1, le=60)] = 20,
) -> ScenePage:
    state = projects.timeline_state(project_id)
    items = state.timeline.scenes
    return ScenePage(
        revision=state.revision,
        scenes=tuple(
            SceneItem(
                id=item.id,
                name=item.name,
                start_us=item.start_us,
                duration_us=item.duration_us,
                layer_count=len(item.layers),
            )
            for item in items[offset : offset + limit]
        ),
        next_offset=offset + limit if offset + limit < len(items) else None,
    )


@router.get("/planning")
def planning(project_id: UUID, projects: Store) -> ScenePlanning:
    state = projects.timeline_state(project_id)
    return ScenePlanning(
        revision=state.revision,
        storyboard=state.timeline.storyboard,
        brand=state.timeline.brand,
    )


@router.post("/edits")
def mutate_scene(project_id: UUID, body: SceneRequest, projects: Store) -> Receipt:
    state = commit_scene_edit(project_id, body, projects)
    return Receipt(
        revision=state.revision,
        scene_ids=tuple(item.id for item in state.timeline.scenes),
        can_undo=state.can_undo,
    )


@router.post("/preview", status_code=202)
def preview_scene(
    project_id: UUID, body: ScenePreview, projects: Store, jobs: Jobs
) -> ExportStatus:
    return jobs.start(
        projects,
        project_id,
        body.revision,
        mode=body.mode,
        preview=True,
        scene_id=body.scene_id,
    )


@router.post("/capture/approvals", status_code=201)
def approve_capture(
    project_id: UUID,
    body: CaptureRequest,
    projects: Store,
    request: Request,
    x_reelio_capture_consent: Annotated[str | None, Header()] = None,
) -> Approval:
    if x_reelio_capture_consent != "approved" or not editor_request(request):
        raise InvalidEdit(
            "Website capture requires explicit confirmation in the local editor."
        )
    return Approval(approval_id=captures.approve(projects, project_id, body))


@router.post("/capture", status_code=202)
def capture(project_id: UUID, body: StartCapture, projects: Store) -> CaptureStatus:
    return captures.start(projects, project_id, body.approval_id, body.kind)


@router.get("/capture/{job_id}")
def get_capture(project_id: UUID, job_id: UUID) -> CaptureStatus:
    return captures.get(project_id, job_id)


@router.delete("/capture/{job_id}")
def cancel_capture(project_id: UUID, job_id: UUID) -> CaptureStatus:
    return captures.cancel(project_id, job_id)


@router.get("/{scene_id}")
def get_scene(project_id: UUID, scene_id: UUID, projects: Store) -> Scene:
    for scene in projects.timeline_state(project_id).timeline.scenes:
        if scene.id == scene_id:
            return scene
    raise ExportNotFound("Scene not found.")


@catalog.get("/capabilities")
def scene_capabilities():
    from reelio_render.motion import RENDER_ENTRY

    return {
        "remotion": any(
            (
                base / "node_modules" / "@remotion" / "renderer" / "package.json"
            ).is_file()
            for base in (RENDER_ENTRY.parent, RENDER_ENTRY.parent.parent)
        )
    }

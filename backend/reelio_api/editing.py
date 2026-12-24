import os
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict

from reelio_core.camera_models import Canvas
from reelio_core.cut import CutBatch, CutOperation, TimelineState
from reelio_core.models import Timestamp
from reelio_render.control import Mode
from reelio_render.jobs import ExportJobs, ExportStatus

from .projects import Store

router = APIRouter(prefix="/api/projects/{project_id}", tags=["editing"])
jobs = ExportJobs(os.environ.get("REELIO_FFMPEG", "ffmpeg"))


def get_export_jobs() -> ExportJobs:
    return jobs


Jobs = Annotated[ExportJobs, Depends(get_export_jobs)]


class RevisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: Timestamp


class ExportRequest(RevisionRequest):
    mode: Mode = "eco"


class DeliveryRequest(ExportRequest):
    canvas: Canvas | None = None


class EditRequest(RevisionRequest):
    edit: CutOperation


class BatchRequest(RevisionRequest):
    edits: CutBatch


@router.get("/timeline/state")
def timeline_state(project_id: UUID, projects: Store) -> TimelineState:
    return projects.timeline_state(project_id)


@router.post("/timeline/edits")
def edit_timeline(
    project_id: UUID, body: EditRequest, projects: Store
) -> TimelineState:
    return projects.edit_timeline(project_id, body.revision, body.edit)


@router.post("/timeline/batch")
def batch_edit(project_id: UUID, body: BatchRequest, projects: Store) -> TimelineState:
    return projects.edit_timeline(project_id, body.revision, body.edits)


@router.post("/timeline/undo")
def undo(project_id: UUID, body: RevisionRequest, projects: Store) -> TimelineState:
    return projects.edit_timeline(project_id, body.revision, "undo")


@router.post("/timeline/redo")
def redo(project_id: UUID, body: RevisionRequest, projects: Store) -> TimelineState:
    return projects.edit_timeline(project_id, body.revision, "redo")


@router.post("/assets/{asset_id}/proxy", status_code=202)
def create_source_proxy(
    project_id: UUID,
    asset_id: UUID,
    body: ExportRequest,
    projects: Store,
    exports: Jobs,
) -> ExportStatus:
    return exports.start(
        projects,
        project_id,
        body.revision,
        preview=True,
        mode=body.mode,
        source_asset_id=asset_id,
    )


@router.post("/exports", status_code=202)
def start_export(
    project_id: UUID, body: DeliveryRequest, projects: Store, exports: Jobs
) -> ExportStatus:
    return exports.start(
        projects, project_id, body.revision, mode=body.mode, canvas_override=body.canvas
    )


@router.get("/exports")
def latest_export(project_id: UUID, exports: Jobs) -> ExportStatus:
    return exports.latest(project_id)


@router.get("/exports/{job_id}")
def export_status(project_id: UUID, job_id: UUID, exports: Jobs) -> ExportStatus:
    return exports.get(project_id, job_id)


@router.post("/exports/{job_id}/cancel")
def cancel_export(project_id: UUID, job_id: UUID, exports: Jobs) -> ExportStatus:
    return exports.cancel(project_id, job_id)


@router.get("/exports/{job_id}/video", response_class=FileResponse)
def export_video(
    project_id: UUID, job_id: UUID, projects: Store, exports: Jobs
) -> FileResponse:
    return FileResponse(
        exports.output(projects, project_id, job_id),
        media_type="video/mp4",
        filename="reelio-export.mp4",
        content_disposition_type="inline",
    )

import logging
import os
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.requests import ClientDisconnect

from reelio_core.errors import (
    EditConflict,
    ExportNotFound,
    InvalidEdit,
    InvalidMedia,
    MediaTooLarge,
    ProbeUnavailable,
    ProjectError,
    ProjectNotFound,
    StorageError,
    UnsupportedExport,
)
from reelio_core.models import (
    Filename,
    MediaAsset,
    Name,
    Project,
    ProjectSettings,
    ProjectSummary,
    Timeline,
)
from reelio_core.store import ProjectSnapshot, ProjectStore
from reelio_transcribe.jobs import TranscriptionNotFound

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/projects", tags=["projects"])

repository_root = Path(__file__).resolve().parents[2]
store = ProjectStore(
    repository_root / os.environ.get("REELIO_PROJECTS_DIR", "data/projects"),
    ffprobe=os.environ.get("REELIO_FFPROBE", "ffprobe"),
)


def get_project_store() -> ProjectStore:
    return store


Store = Annotated[ProjectStore, Depends(get_project_store)]


class CreateProjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    settings: ProjectSettings = Field(default_factory=ProjectSettings)


@router.post("", status_code=201)
def create_project(body: CreateProjectRequest, projects: Store) -> Project:
    return projects.create(body.name, body.settings)


@router.get("")
def list_projects(projects: Store) -> list[ProjectSummary]:
    return projects.list_projects()


@router.get("/{project_id}")
def load_project(project_id: UUID, projects: Store) -> Project:
    return projects.load(project_id)


@router.get("/{project_id}/snapshot")
def get_project_snapshot(project_id: UUID, projects: Store) -> ProjectSnapshot:
    return projects.project_snapshot(project_id)


@router.get("/{project_id}/assets/{asset_id}")
def get_media_metadata(project_id: UUID, asset_id: UUID, projects: Store) -> MediaAsset:
    for asset in projects.load(project_id).assets:
        if asset.id == asset_id:
            return asset
    raise HTTPException(
        status_code=404, detail="Media asset not found in this project."
    )


@router.get("/{project_id}/timeline")
def load_timeline(project_id: UUID, projects: Store) -> Timeline:
    return projects.load(project_id).timeline


@router.post(
    "/{project_id}/assets",
    status_code=201,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/octet-stream": {
                    "schema": {"type": "string", "format": "binary"}
                }
            },
        }
    },
)
async def import_asset(
    project_id: UUID,
    filename: Annotated[Filename, Query()],
    request: Request,
    projects: Store,
) -> MediaAsset:
    if (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        != "application/octet-stream"
    ):
        raise HTTPException(
            status_code=415, detail="Send the file as application/octet-stream."
        )
    try:
        return await projects.import_media(project_id, filename, request.stream())
    except ClientDisconnect as error:
        raise HTTPException(
            status_code=400, detail="The media upload was interrupted."
        ) from error


async def handle_project_error(_request: Request, error: ProjectError) -> JSONResponse:
    status_codes = {
        ProjectNotFound: 404,
        ExportNotFound: 404,
        TranscriptionNotFound: 404,
        EditConflict: 409,
        InvalidEdit: 422,
        UnsupportedExport: 422,
        StorageError: 500,
        InvalidMedia: 422,
        MediaTooLarge: 413,
        ProbeUnavailable: 503,
    }
    status = status_codes.get(type(error), 500)
    if status == 500:
        logger.error("Local project storage error", exc_info=error)
    return JSONResponse(status_code=status, content={"detail": str(error)})

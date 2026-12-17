import logging
import os
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from threading import Semaphore
from typing import Annotated
from uuid import UUID

from anyio import CapacityLimiter, WouldBlock
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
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
from reelio_core.probe import media_content_type
from reelio_core.store import (
    ProjectIntegrity,
    ProjectSnapshot,
    ProjectStore,
    media_fingerprint,
)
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


@router.get("/{project_id}/integrity")
def check_integrity(project_id: UUID, projects: Store) -> ProjectIntegrity:
    return projects.integrity(project_id)


@router.get("/{project_id}/summary")
def project_summary(project_id: UUID, projects: Store) -> ProjectSummary:
    project = projects.load(project_id)
    return ProjectSummary(
        id=project.id,
        name=project.name,
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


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


@router.get("/{project_id}/assets/{asset_id}/content", response_class=FileResponse)
def media_content(project_id: UUID, asset_id: UUID, projects: Store) -> FileResponse:
    asset = get_media_metadata(project_id, asset_id, projects)
    return FileResponse(
        projects.media_path(project_id, asset_id),
        media_type=media_content_type(asset),
        headers={"X-Content-Type-Options": "nosniff"},
    )


thumbnail_workers = Semaphore(2)
import_slots = CapacityLimiter(2)


@lru_cache(maxsize=64)
def _video_thumbnail(
    media: Path,
    identity: tuple[int, ...],
    ffmpeg: str,
    at_us: int = 0,
    output: bool = False,
) -> bytes:
    del identity  # The complete observed source identity forms part of the key.
    command = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-filter_threads",
        "1",
        "-protocol_whitelist",
        "fd",
        "-format_whitelist",
        "mov,matroska,ogg",
        "-threads",
        "1",
        "-ss",
        str(at_us / 1_000_000),
        "-i",
        "fd:",
        "-map",
        "0:V:0",
        "-frames:v",
        "1",
        "-vf",
        "scale=1280:1280:force_original_aspect_ratio=decrease"
        if output
        else "scale=320:180:force_original_aspect_ratio=decrease",
        "-threads",
        "1",
        "-c:v",
        "mjpeg",
        "-f",
        "image2pipe",
        "pipe:1",
    ]
    nice = shutil.which("nice")
    if nice:
        command = [nice, "-n", "10", *command]
    with thumbnail_workers, media.open("rb") as source:
        result = subprocess.run(
            command, stdin=source, capture_output=True, timeout=8, check=True
        )
    if not result.stdout:
        raise OSError("Video thumbnail contains no image data")
    return result.stdout


@router.get("/{project_id}/assets/{asset_id}/thumbnail", response_class=Response)
def video_thumbnail(
    project_id: UUID,
    asset_id: UUID,
    projects: Store,
    at_us: Annotated[int, Query(ge=0, le=2**53 - 1)] = 0,
) -> Response:
    asset = get_media_metadata(project_id, asset_id, projects)
    if asset.kind != "video":
        raise HTTPException(
            status_code=404, detail="This asset has no video thumbnail."
        )
    media = projects.media_path(project_id, asset_id)
    try:
        jpeg = _video_thumbnail(
            media,
            media_fingerprint(media),
            os.environ.get("REELIO_FFMPEG", "ffmpeg"),
            at_us,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise HTTPException(
            status_code=422, detail="Could not read a thumbnail from this video."
        ) from error
    return Response(
        jpeg,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=86400"},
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
    initialize_timeline: bool = False,
) -> MediaAsset:
    if (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        != "application/octet-stream"
    ):
        raise HTTPException(
            status_code=415, detail="Send the file as application/octet-stream."
        )
    try:
        import_slots.acquire_nowait()
    except WouldBlock as error:
        raise EditConflict(
            "Two media imports are active. Retry when one finishes."
        ) from error
    try:
        return await projects.import_media(
            project_id,
            filename,
            request.stream(),
            initialize_timeline=initialize_timeline,
        )
    except ClientDisconnect as error:
        raise HTTPException(
            status_code=400, detail="The media upload was interrupted."
        ) from error
    finally:
        import_slots.release()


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

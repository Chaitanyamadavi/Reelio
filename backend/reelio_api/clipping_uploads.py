import os
import re
import shutil
from threading import Lock
from typing import Annotated
from uuid import UUID, uuid4

from anyio import CapacityLimiter, WouldBlock, to_thread
from fastapi import APIRouter, Request
from pydantic import Field

from reelio_core import store as storage
from reelio_core.errors import (
    EditConflict,
    ExportNotFound,
    InvalidEdit,
    InvalidMedia,
    MediaTooLarge,
    StorageError,
)
from reelio_core.models import Filename, MediaAsset
from reelio_core.schema import SchemaV1
from reelio_core.store import write_document

from .projects import Store

router = APIRouter(
    prefix="/api/projects/{project_id}/clipping/uploads", tags=["clipping"]
)
MAX_CHUNK = 8 * 1024 * 1024
MAX_DRAFTS = 16
upload_lock = Lock()
chunk_slots = CapacityLimiter(4)


class UploadRequest(SchemaV1):
    filename: Filename
    size: Annotated[int, Field(strict=True, gt=0)]
    id: UUID = Field(default_factory=uuid4)
    initialize_timeline: bool = False


class UploadStatus(UploadRequest):
    offset: int
    asset: MediaAsset | None = None


def _paths(store, project_id, identifier):
    root = store.clipping_directory(project_id)
    directory = root / "uploads"
    if directory.is_symlink() or directory.resolve() != directory:
        raise StorageError("Invalid upload directory.")
    document, data = (
        directory / f"{identifier}.json",
        directory / f"{identifier}.partial",
    )
    if document.is_symlink() or data.is_symlink():
        raise StorageError("Invalid resumable upload.")
    return directory, document, data


def _status(store, project_id, identifier):
    directory, document, data = _paths(store, project_id, identifier)
    asset = next(
        (asset for asset in store.load(project_id).assets if asset.id == identifier),
        None,
    )
    if asset:
        size = store.media_path(project_id, identifier).stat().st_size
        return UploadStatus(
            id=identifier, filename=asset.filename, size=size, offset=size, asset=asset
        )
    if not document.is_file():
        raise ExportNotFound("Resumable upload not found.")
    draft = UploadRequest.model_validate_json(document.read_bytes())
    if not data.is_file():
        store.recover_resumable_media(project_id, identifier, data)
    return UploadStatus(
        **draft.model_dump(), offset=data.stat().st_size if data.is_file() else 0
    )


@router.post("", status_code=201)
def create_upload(
    project_id: UUID, body: UploadRequest, projects: Store
) -> UploadStatus:
    if (
        not body.filename.strip()
        or body.filename in {".", ".."}
        or re.search(r"[\\/\x00-\x1f]", body.filename)
    ):
        raise InvalidMedia(
            "Provide a filename without directory components or control characters."
        )
    if body.size > storage.MAX_MEDIA_BYTES:
        raise MediaTooLarge("The file exceeds Reelio’s media size limit.")
    with upload_lock:
        project = projects.load(project_id)
        directory, document, data = _paths(projects, project_id, body.id)
        if document.exists() or any(item.id == body.id for item in project.assets):
            existing = _status(projects, project_id, body.id)
            if (existing.filename, existing.size) != (body.filename, body.size):
                raise EditConflict(
                    "This upload ID already belongs to a different file."
                )
            return existing
        if (
            shutil.disk_usage(projects.root).free - storage.MEDIA_DISK_RESERVE
            < body.size
        ):
            raise StorageError(
                "Free enough disk space for the recording and a 512 MiB reserve."
            )
        directory.mkdir(parents=True, exist_ok=True)
        if sum(1 for _ in directory.glob("*.json")) >= MAX_DRAFTS:
            raise EditConflict(
                "Too many incomplete uploads. Finish or discard an existing upload."
            )
        write_document(body, document)
        return UploadStatus(**body.model_dump(), offset=0)


@router.get("")
def pending_uploads(project_id: UUID, projects: Store) -> tuple[UploadStatus, ...]:
    with upload_lock:
        directory, _, _ = _paths(projects, project_id, uuid4())
        uploads = []
        for document in sorted(directory.glob("*.json"))[:MAX_DRAFTS]:
            try:
                identifier = UUID(document.stem)
                current = _status(projects, project_id, identifier)
            except (ValueError, ExportNotFound, StorageError):
                continue
            if current.asset is None:
                uploads.append(current)
        return tuple(uploads)


@router.get("/{upload_id}")
def upload_status(project_id: UUID, upload_id: UUID, projects: Store) -> UploadStatus:
    with upload_lock:
        return _status(projects, project_id, upload_id)


@router.patch("/{upload_id}")
async def append(
    project_id: UUID, upload_id: UUID, offset: int, request: Request, projects: Store
) -> UploadStatus:
    try:
        chunk_slots.acquire_nowait()
    except WouldBlock as error:
        raise EditConflict(
            "Several upload chunks are active. Retry this chunk shortly."
        ) from error
    try:
        chunk = bytearray()
        async for block in request.stream():
            if len(chunk) + len(block) > MAX_CHUNK:
                raise MediaTooLarge("Upload chunks must be 8 MiB or smaller.")
            chunk.extend(block)
        if not chunk:
            raise InvalidMedia("An upload chunk cannot be empty.")
        return await to_thread.run_sync(
            _save_chunk, projects, project_id, upload_id, offset, chunk
        )
    finally:
        chunk_slots.release()


def _save_chunk(projects, project_id, upload_id, offset, chunk):
    with upload_lock:
        current = _status(projects, project_id, upload_id)
        if current.asset is not None:
            return current
        if offset != current.offset:
            raise EditConflict(
                "The upload offset changed. Read its current offset and resume."
            )
        if offset + len(chunk) > current.size:
            raise InvalidMedia("The bytes exceed the declared recording length.")
        directory, _, target = _paths(projects, project_id, upload_id)
        if shutil.disk_usage(directory).free - storage.MEDIA_DISK_RESERVE < len(chunk):
            raise StorageError("Free disk space before resuming the upload.")
        with target.open("a+b") as stream:
            try:
                stream.write(chunk)
                stream.flush()
                os.fsync(stream.fileno())
            except OSError as error:
                stream.truncate(offset)
                raise StorageError("Could not store this upload chunk.") from error
        return current.model_copy(update={"offset": offset + len(chunk)})


@router.post("/{upload_id}/complete")
def complete(project_id: UUID, upload_id: UUID, projects: Store) -> UploadStatus:
    return finish_upload(project_id, upload_id, projects)


def finish_upload(project_id, upload_id, projects, *, workflow=False) -> UploadStatus:
    with upload_lock:
        current = _status(projects, project_id, upload_id)
        if current.asset is not None:
            return current
        if workflow and current.initialize_timeline:
            raise InvalidEdit("Stage workflow uploads without timeline initialization.")
        if current.offset != current.size:
            raise EditConflict(
                "Finish uploading the declared recording before importing it."
            )
        _, document, target = _paths(projects, project_id, upload_id)
        asset = projects.finish_resumable_media(
            project_id,
            upload_id,
            current.filename,
            target,
            current.initialize_timeline,
        )
        document.unlink(missing_ok=True)
        return current.model_copy(update={"asset": asset})


@router.delete("/{upload_id}")
def discard_upload(project_id: UUID, upload_id: UUID, projects: Store) -> UploadStatus:
    with upload_lock:
        current = _status(projects, project_id, upload_id)
        if current.asset:
            raise EditConflict("Completed recordings are project assets.")
        _, document, target = _paths(projects, project_id, upload_id)
        target.unlink(missing_ok=True)
        document.unlink(missing_ok=True)
        return current.model_copy(update={"offset": 0})

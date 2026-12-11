import os
import shutil
from collections.abc import AsyncIterable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Lock
from typing import Literal
from uuid import UUID

import anyio
from pydantic import BaseModel, Field, ValidationError

from .cut import (
    AddClip,
    TimelineEdit,
    TimelineHistory,
    TimelineState,
    change_timeline,
)
from .errors import (
    EditConflict,
    InvalidMedia,
    MediaTooLarge,
    ProjectNotFound,
    StorageError,
)
from .models import (
    MediaAsset,
    Project,
    ProjectSettings,
    ProjectSummary,
    Resolution,
    Timeline,
    Timestamp,
)
from .probe import probe_media

MAX_MEDIA_BYTES = 16 * 1024**3
MEDIA_DISK_RESERVE = 512 * 1024**2


class ProjectSnapshot(BaseModel):
    project: Project
    revision: Timestamp


class StoredProject(Project):
    timeline_history: TimelineHistory = Field(default_factory=TimelineHistory)
    edit_receipts: dict[UUID, Timestamp] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )


def _project_view(document: StoredProject) -> Project:
    return Project.model_validate(
        {
            key: value
            for key, value in document
            if key not in {"timeline_history", "edit_receipts"}
        }
    )


def _timeline_state(document: StoredProject) -> TimelineState:
    history = document.timeline_history
    return TimelineState(
        revision=history.revision,
        timeline=document.timeline,
        can_undo=bool(history.undo),
        can_redo=bool(history.redo),
    )


class ProjectStore:
    """Manage projects in a storage root owned by a single local backend process."""

    def __init__(self, root: Path, ffprobe: str = "ffprobe") -> None:
        self.root = root.resolve()
        self.ffprobe = ffprobe
        self._write_lock = Lock()

    def create(self, name: str, settings: ProjectSettings) -> Project:
        now = datetime.now(UTC)
        project = Project(name=name, settings=settings, created_at=now, updated_at=now)
        directory = self.root / str(project.id)
        try:
            with self._write_lock:
                self.root.mkdir(parents=True, exist_ok=True)
                directory.mkdir()
                try:
                    self._write(project, directory)
                except OSError:
                    directory.rmdir()
                    raise
        except OSError as error:
            raise StorageError("Could not create the project.") from error
        return project

    def list_projects(self) -> list[ProjectSummary]:
        summaries = []
        try:
            if not self.root.exists():
                return []
            for directory in self.root.iterdir():
                try:
                    project_id = UUID(directory.name)
                except ValueError:
                    continue
                if directory.name != str(project_id):
                    continue
                try:
                    project = self.load(project_id)
                except ProjectNotFound:
                    continue
                summaries.append(
                    ProjectSummary(
                        id=project.id,
                        name=project.name,
                        created_at=project.created_at,
                        updated_at=project.updated_at,
                    )
                )
        except OSError as error:
            raise StorageError("Could not list the projects.") from error
        return sorted(
            summaries, key=lambda item: (item.updated_at, item.id), reverse=True
        )

    def load(self, project_id: UUID) -> Project:
        return _project_view(self._load_document(project_id))

    def _project_directory(self, project_id: UUID) -> Path:
        if not isinstance(project_id, UUID):
            raise ProjectNotFound("Project not found.")
        directory = self.root / str(project_id)
        if (
            directory.is_symlink()
            or directory.is_junction()
            or directory.resolve() != directory
        ):
            raise ProjectNotFound("Project not found.")
        return directory

    def _load_document(self, project_id: UUID) -> StoredProject:
        try:
            manifest = self._project_directory(project_id) / "project.json"
            if manifest.is_symlink() or not manifest.is_file():
                raise ProjectNotFound("Project not found.")
            project = StoredProject.model_validate_json(manifest.read_bytes())
        except (FileNotFoundError, NotADirectoryError) as error:
            raise ProjectNotFound("Project not found.") from error
        except (OSError, ValidationError) as error:
            raise StorageError("Could not read the project document.") from error
        if project.id != project_id:
            raise StorageError("The project document does not match its directory.")
        return project

    def project_snapshot(self, project_id: UUID) -> ProjectSnapshot:
        current = self._load_document(project_id)
        return ProjectSnapshot(
            project=_project_view(current), revision=current.timeline_history.revision
        )

    def timeline_state(self, project_id: UUID) -> TimelineState:
        return _timeline_state(self._load_document(project_id))

    def edit_timeline(
        self,
        project_id: UUID,
        revision: int,
        action: TimelineEdit,
    ) -> TimelineState:
        state, _ = self._edit(project_id, revision, action)
        return state

    def apply_planned_edit(
        self,
        project_id: UUID,
        revision: int,
        token: UUID,
        action: TimelineEdit,
    ) -> int:
        _, committed = self._edit(project_id, revision, action, token)
        return committed

    def planned_edit_revision(self, project_id: UUID, token: UUID) -> int | None:
        return self._load_document(project_id).edit_receipts.get(token)

    def _edit(
        self,
        project_id: UUID,
        revision: int,
        action: TimelineEdit,
        token: UUID | None = None,
    ) -> tuple[TimelineState, int]:
        with self._write_lock:
            current = self._load_document(project_id)
            if token is not None and token in current.edit_receipts:
                return _timeline_state(current), current.edit_receipts[token]
            self._check_revision(current, revision)
            timeline, history = change_timeline(
                _project_view(current), current.timeline_history, action
            )
            if token is None and history == current.timeline_history:
                return _timeline_state(current), revision
            receipts = dict(current.edit_receipts)
            if token is not None:
                if len(receipts) >= 4096:
                    raise EditConflict(
                        "This project reached its Director checkpoint limit. Use a new project for additional automated stages."
                    )
                receipts[token] = history.revision
            updated = self._updated(
                current,
                timeline=timeline,
                timeline_history=history,
                edit_receipts=receipts,
            )
            try:
                self._write(updated, self._project_directory(project_id))
            except OSError as error:
                raise StorageError("Could not save the timeline edit.") from error
            return _timeline_state(updated), history.revision

    def export_snapshot(self, project_id: UUID, revision: int) -> Project:
        current = self._load_document(project_id)
        self._check_revision(current, revision)
        return _project_view(current)

    @staticmethod
    def _check_revision(document: StoredProject, revision: int) -> None:
        if document.timeline_history.revision != revision:
            raise EditConflict("The timeline changed. Reload it before trying again.")

    def _owned_directory(
        self,
        project_id: UUID,
        name: Literal[
            "media", "exports", "transcripts", "visual", "clipping", "director"
        ],
    ) -> Path:
        directory = self._project_directory(project_id) / name
        if (
            directory.is_symlink()
            or directory.is_junction()
            or directory.resolve() != directory
        ):
            raise StorageError(f"The project {name} directory is invalid.")
        return directory

    def media_path(self, project_id: UUID, asset_id: UUID) -> Path:
        if not isinstance(asset_id, UUID):
            raise InvalidMedia("Invalid source media identifier.")
        path = self._owned_directory(project_id, "media") / str(asset_id)
        if path.is_symlink() or not path.is_file():
            raise InvalidMedia("An imported source file is missing or unavailable.")
        return path

    def director_directory(self, project_id: UUID) -> Path:
        return self._owned_directory(project_id, "director")

    def clipping_directory(self, project_id: UUID) -> Path:
        return self._owned_directory(project_id, "clipping")

    def visual_directory(self, project_id: UUID) -> Path:
        return self._owned_directory(project_id, "visual")

    def transcripts_directory(self, project_id: UUID) -> Path:
        return self._owned_directory(project_id, "transcripts")

    def exports_directory(self, project_id: UUID) -> Path:
        return self._owned_directory(project_id, "exports")

    @staticmethod
    def _updated(current: StoredProject, **changes: object) -> StoredProject:
        return StoredProject.model_validate(
            {
                **dict(current),
                **changes,
                "updated_at": max(
                    datetime.now(UTC), current.updated_at + timedelta(microseconds=1)
                ),
            }
        )

    async def import_media(
        self,
        project_id: UUID,
        filename: str,
        chunks: AsyncIterable[bytes],
        *,
        initialize_timeline: bool = False,
    ) -> MediaAsset:
        if (
            not filename.strip()
            or len(filename) > 255
            or filename in {".", ".."}
            or any(character in "/\\" or ord(character) < 32 for character in filename)
        ):
            raise InvalidMedia(
                "Provide a filename without directory components or control characters."
            )

        await anyio.to_thread.run_sync(self.load, project_id)
        try:
            directory = self._owned_directory(project_id, "media")
            directory.mkdir(exist_ok=True)

            size = 0
            disk_budget = max(0, shutil.disk_usage(directory).free - MEDIA_DISK_RESERVE)
            with TemporaryDirectory(dir=directory, prefix=".import-") as staging:
                staged = Path(staging) / "source"
                async with await anyio.open_file(staged, "xb") as output:
                    async for chunk in chunks:
                        size += len(chunk)
                        if size > MAX_MEDIA_BYTES:
                            raise MediaTooLarge(
                                "The file exceeds Reelio’s media size limit."
                            )
                        if size > disk_budget:
                            raise StorageError(
                                "Free enough disk space for the media and a 512 MiB reserve."
                            )
                        await output.write(chunk)
                    if size == 0:
                        raise InvalidMedia("The media file is empty.")
                    await output.flush()
                    await anyio.to_thread.run_sync(os.fsync, output.wrapped.fileno())
                return await anyio.to_thread.run_sync(
                    self._finish_import,
                    project_id,
                    filename,
                    staged,
                    initialize_timeline,
                )
        except OSError as error:
            raise StorageError("Could not store the media file.") from error

    def finish_resumable_media(
        self,
        project_id: UUID,
        upload_id: UUID,
        filename: str,
        staged: Path,
        initialize_timeline: bool,
    ) -> MediaAsset:
        self._owned_directory(project_id, "media").mkdir(exist_ok=True)
        return self._finish_import(
            project_id, filename, staged, initialize_timeline, asset_id=upload_id
        )

    def recover_resumable_media(
        self, project_id: UUID, upload_id: UUID, staged: Path
    ) -> None:
        with self._write_lock:
            document = self._load_document(project_id)
            if staged.exists() or any(
                asset.id == upload_id for asset in document.assets
            ):
                return
            destination = self._owned_directory(project_id, "media") / str(upload_id)
            if destination.is_file() and not destination.is_symlink():
                destination.rename(staged)

    def _finish_import(
        self,
        project_id: UUID,
        filename: str,
        staged: Path,
        initialize_timeline: bool = False,
        asset_id: UUID | None = None,
    ) -> MediaAsset:
        asset = probe_media(staged, filename, self.ffprobe)
        if asset_id is not None:
            asset = asset.model_copy(update={"id": asset_id})
        with self._write_lock:
            current = self._load_document(project_id)
            directory = self._project_directory(project_id)
            destination = self._owned_directory(project_id, "media") / str(asset.id)
            existing = next(
                (item for item in current.assets if item.id == asset.id), None
            )
            if existing:
                if asset_id is None:
                    raise StorageError("A generated media identifier already exists.")
                return existing
            updated = self._updated(current, assets=(*current.assets, asset))
            if (
                initialize_timeline
                and updated.timeline_history.revision == 0
                and not updated.timeline.tracks
                and asset.kind == "video"
                and asset.duration_us
            ):
                settings = updated.settings
                if (
                    asset.resolution
                    and asset.resolution.height > asset.resolution.width
                ):
                    settings = ProjectSettings(
                        resolution=Resolution(width=1080, height=1920)
                    )
                timeline, history = change_timeline(
                    _project_view(updated),
                    updated.timeline_history,
                    AddClip(operation="add", asset_id=asset.id),
                )
                updated = self._updated(
                    updated,
                    settings=settings,
                    timeline=timeline,
                    timeline_history=history,
                )
            if destination.exists() or destination.is_symlink():
                raise StorageError("The generated media identifier is already in use.")
            staged.rename(destination)
            try:
                self._write(updated, directory)
            except OSError:
                if asset_id is None:
                    destination.unlink()
                else:
                    destination.rename(staged)
                raise
        return asset

    def import_generated(
        self, project_id: UUID, files: list[Path], check: Callable[[], None]
    ) -> tuple[MediaAsset, ...]:
        """Publish generated media and their manifest entries together."""
        if not files:
            return ()
        assets = tuple(probe_media(path, path.name, self.ffprobe) for path in files)
        published = []
        with self._write_lock:
            current = self._load_document(project_id)
            directory = self._owned_directory(project_id, "media")
            updated = self._updated(current, assets=(*current.assets, *assets))
            try:
                directory.mkdir(exist_ok=True)
                for path, asset in zip(files, assets, strict=True):
                    destination = directory / str(asset.id)
                    with path.open("rb") as source, destination.open("xb") as output:
                        published.append(destination)
                        shutil.copyfileobj(source, output)
                        output.flush()
                        os.fsync(output.fileno())
                check()
                self._write(updated, self._project_directory(project_id))
            except BaseException:
                for path in published:
                    path.unlink(missing_ok=True)
                raise
        return assets

    def create_short(
        self,
        source_id: UUID,
        short_id: UUID,
        name: str,
        settings: ProjectSettings,
        asset_ids: tuple[UUID, ...],
        checks: dict[UUID, tuple[int, ...]],
        build: Callable[[Project], Timeline],
    ) -> ProjectSnapshot:
        with self._write_lock:
            source = self.load(source_id)
            target = self._project_directory(short_id)
            if target.exists():
                return self.project_snapshot(short_id)
            selected = tuple(asset for asset in source.assets if asset.id in asset_ids)
            if len(selected) != len(set(asset_ids)):
                raise InvalidMedia("A selected project source has been removed.")
            now = datetime.now(UTC)
            base = Project(
                id=short_id,
                name=name,
                created_at=now,
                updated_at=now,
                settings=settings,
                assets=selected,
            )
            timeline, history = change_timeline(base, TimelineHistory(), build)
            document = StoredProject.model_validate(
                {**dict(base), "timeline": timeline, "timeline_history": history}
            )
            with TemporaryDirectory(prefix=".short-", dir=self.root) as directory:
                staged = Path(directory)
                media = staged / "media"
                media.mkdir()
                try:
                    for asset in selected:
                        path = self.media_path(source_id, asset.id)
                        if (
                            asset.id in checks
                            and media_fingerprint(path) != checks[asset.id]
                        ):
                            raise EditConflict(
                                "Source media changed. Run clipping analysis again."
                            )
                        linked = media / str(asset.id)
                        os.link(path, linked, follow_symlinks=False)
                        if linked.is_symlink() or (
                            asset.id in checks
                            and media_fingerprint(linked) != checks[asset.id]
                        ):
                            raise EditConflict(
                                "Source media changed while preparing this short."
                            )
                    self._write(document, staged)
                    staged.rename(target)
                except OSError as error:
                    raise StorageError(
                        "Could not share the project-owned media with the short."
                    ) from error
            return ProjectSnapshot(
                project=_project_view(document), revision=history.revision
            )

    @staticmethod
    def _write(project: Project, directory: Path) -> None:
        write_document(project, directory / "project.json")


def media_fingerprint(path: Path) -> tuple[int, ...]:
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def write_document(document: BaseModel, destination: Path) -> None:
    temporary_path = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=destination.parent,
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(document.model_dump_json(indent=2) + "\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        temporary_path.replace(destination)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

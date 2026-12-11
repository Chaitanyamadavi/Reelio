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
    Timestamp,
)
from .probe import probe_media

MAX_MEDIA_BYTES = 1024**3


class ProjectSnapshot(BaseModel):
    project: Project
    revision: Timestamp


class StoredProject(Project):
    timeline_history: TimelineHistory = Field(default_factory=TimelineHistory)


def _project_view(document: StoredProject) -> Project:
    return Project.model_validate(
        {key: value for key, value in document if key != "timeline_history"}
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
        with self._write_lock:
            current = self._load_document(project_id)
            self._check_revision(current, revision)
            timeline, history = change_timeline(
                _project_view(current), current.timeline_history, action
            )
            if history == current.timeline_history:
                return _timeline_state(current)
            updated = self._updated(
                current, timeline=timeline, timeline_history=history
            )
            try:
                self._write(updated, self._project_directory(project_id))
            except OSError as error:
                raise StorageError("Could not save the timeline edit.") from error
            return _timeline_state(updated)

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
        name: Literal["media", "exports", "transcripts", "visual"],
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
            with TemporaryDirectory(dir=directory, prefix=".import-") as staging:
                staged = Path(staging) / "source"
                async with await anyio.open_file(staged, "xb") as output:
                    async for chunk in chunks:
                        size += len(chunk)
                        if size > MAX_MEDIA_BYTES:
                            raise MediaTooLarge("Media files must be 1 GiB or smaller.")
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

    def _finish_import(
        self,
        project_id: UUID,
        filename: str,
        staged: Path,
        initialize_timeline: bool = False,
    ) -> MediaAsset:
        asset = probe_media(staged, filename, self.ffprobe)
        with self._write_lock:
            current = self._load_document(project_id)
            directory = self._project_directory(project_id)
            destination = self._owned_directory(project_id, "media") / str(asset.id)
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
                destination.unlink()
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

    @staticmethod
    def _write(project: Project, directory: Path) -> None:
        write_document(project, directory / "project.json")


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

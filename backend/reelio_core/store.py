import os
from collections.abc import AsyncIterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Lock
from uuid import UUID

import anyio
from pydantic import ValidationError

from .errors import InvalidMedia, MediaTooLarge, ProjectNotFound, StorageError
from .models import MediaAsset, Project, ProjectSettings, ProjectSummary
from .probe import probe_media

MAX_MEDIA_BYTES = 1024**3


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
        if not isinstance(project_id, UUID):
            raise ProjectNotFound("Project not found.")
        manifest = self.root / str(project_id) / "project.json"
        try:
            if (
                manifest.parent.is_symlink()
                or manifest.parent.is_junction()
                or manifest.is_symlink()
                or not manifest.is_file()
            ):
                raise ProjectNotFound("Project not found.")
            project = Project.model_validate_json(manifest.read_bytes())
        except (FileNotFoundError, NotADirectoryError) as error:
            raise ProjectNotFound("Project not found.") from error
        except (OSError, ValidationError) as error:
            raise StorageError("Could not read the project document.") from error
        if project.id != project_id:
            raise StorageError("The project document does not match its directory.")
        return project

    async def import_media(
        self, project_id: UUID, filename: str, chunks: AsyncIterable[bytes]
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
        directory = self.root / str(project_id) / "media"
        try:
            if directory.is_symlink() or directory.is_junction():
                raise StorageError("The project media directory is invalid.")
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
                    self._finish_import, project_id, filename, staged
                )
        except OSError as error:
            raise StorageError("Could not store the media file.") from error

    def _finish_import(
        self, project_id: UUID, filename: str, staged: Path
    ) -> MediaAsset:
        asset = probe_media(staged, filename, self.ffprobe)
        directory = self.root / str(project_id)
        destination = directory / "media" / str(asset.id)
        with self._write_lock:
            current = self.load(project_id)
            updated = Project.model_validate(
                {
                    **current.model_dump(),
                    "assets": (*current.assets, asset),
                    "updated_at": max(
                        datetime.now(UTC),
                        current.updated_at + timedelta(microseconds=1),
                    ),
                }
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

    @staticmethod
    def _write(project: Project, directory: Path) -> None:
        temporary_path = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=directory, suffix=".tmp", delete=False
            ) as temporary:
                temporary_path = Path(temporary.name)
                temporary.write(project.model_dump_json(indent=2) + "\n")
                temporary.flush()
                os.fsync(temporary.fileno())
            temporary_path.replace(directory / "project.json")
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

import logging
from pathlib import Path
from threading import Lock, Thread
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict

from reelio_core.errors import EditConflict, ExportNotFound, ProjectError
from reelio_core.store import ProjectStore

from .ffmpeg import RenderFailed, RenderPlan, build_plan, render_mp4

logger = logging.getLogger(__name__)


class ExportStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    project_id: UUID
    revision: int
    status: Literal["queued", "running", "succeeded", "failed"] = "queued"
    error: str | None = None


class ExportJobs:
    def __init__(self, ffmpeg: str = "ffmpeg"):
        self.ffmpeg = ffmpeg
        self._jobs: dict[UUID, ExportStatus] = {}
        self._active: UUID | None = None
        self._lock = Lock()

    def start(
        self, store: ProjectStore, project_id: UUID, revision: int
    ) -> ExportStatus:
        plan = build_plan(store.export_snapshot(project_id, revision))
        with self._lock:
            if self._active is not None:
                raise EditConflict(
                    "An export is already running. Try again when it finishes."
                )
            job = ExportStatus(id=uuid4(), project_id=project_id, revision=revision)
            self._jobs[job.id] = job
            self._active = job.id
            if len(self._jobs) > 64:
                del self._jobs[next(iter(self._jobs))]
            try:
                Thread(
                    target=self._render, args=(store, job, plan), daemon=True
                ).start()
            except RuntimeError as error:
                del self._jobs[job.id]
                self._active = None
                raise EditConflict(
                    "The export worker could not start. Try again."
                ) from error
        return job

    def get(self, project_id: UUID, job_id: UUID) -> ExportStatus:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None or job.project_id != project_id:
            raise ExportNotFound("Export not found.")
        return job

    def latest(self, project_id: UUID) -> ExportStatus:
        with self._lock:
            for job in reversed(self._jobs.values()):
                if job.project_id == project_id:
                    return job
        raise ExportNotFound("No recent export for this project.")

    def output(self, store: ProjectStore, project_id: UUID, job_id: UUID) -> Path:
        job = self.get(project_id, job_id)
        if job.status != "succeeded":
            raise EditConflict("The export is not ready for playback.")
        output = store.exports_directory(project_id) / f"{job.id}.mp4"
        if output.is_symlink() or not output.is_file():
            raise ExportNotFound("The exported video is unavailable.")
        return output

    def _render(self, store: ProjectStore, job: ExportStatus, plan: RenderPlan) -> None:
        with self._lock:
            self._jobs[job.id] = job.model_copy(update={"status": "running"})
        message = None
        try:
            directory = store.exports_directory(job.project_id)
            directory.mkdir(exist_ok=True)
            render_mp4(
                plan,
                lambda asset_id: store.media_path(job.project_id, asset_id),
                directory / f"{job.id}.mp4",
                self.ffmpeg,
            )
        except (RenderFailed, ProjectError) as error:
            message = str(error)
        except Exception:
            logger.exception("Export failed")
            message = "Reelio could not complete the export or save the output."
        with self._lock:
            self._jobs[job.id] = job.model_copy(
                update={
                    "status": "failed" if message else "succeeded",
                    "error": message,
                }
            )
            self._active = None

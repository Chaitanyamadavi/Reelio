import asyncio
import logging
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from time import monotonic
from uuid import UUID, uuid4

from reelio_core.capture import (
    CaptureKind,
    CaptureRequest,
    CaptureStatus,
    validate_plan,
)
from reelio_core.errors import EditConflict, ExportNotFound, InvalidEdit, ProjectError
from reelio_core.resources import heavy_work, log_job_result
from reelio_core.store import ProjectStore
from reelio_render.control import RenderCancelled, RenderControl
from reelio_render.errors import RenderFailed

from .browser import run_capture

logger = logging.getLogger(__name__)


class CaptureJobs:
    def __init__(self, ffmpeg: str = "ffmpeg"):
        self.ffmpeg = ffmpeg
        self.lock = Lock()
        self.approvals: dict[UUID, tuple[UUID, CaptureRequest, float]] = {}
        self.jobs: dict[UUID, CaptureStatus] = {}
        self.active: tuple[UUID, Event, Thread] | None = None

    def approve(
        self, store: ProjectStore, project: UUID, request: CaptureRequest
    ) -> UUID:
        store.load(project)
        try:
            validate_plan(request)
        except ValueError as error:
            raise InvalidEdit(str(error)) from error
        approval = uuid4()
        with self.lock:
            now = monotonic()
            self.approvals = {
                key: item for key, item in self.approvals.items() if item[2] > now
            }
            if len(self.approvals) >= 32:
                raise EditConflict("Too many pending capture approvals.")
            self.approvals[approval] = project, request, now + 180
        return approval

    def start(
        self,
        store: ProjectStore,
        project: UUID,
        approval: UUID,
        kind: CaptureKind | None,
    ) -> CaptureStatus:
        with self.lock:
            item = self.approvals.get(approval)
            if not item or item[0] != project or item[2] <= monotonic():
                raise InvalidEdit(
                    "Approve these capture settings in the Reelio editor first."
                )
            request = item[1]
            if kind is not None and request.kind != kind:
                raise InvalidEdit("The approval is for a different capture operation.")
            if self.active is not None or not heavy_work.acquire(blocking=False):
                raise EditConflict(
                    "Reelio is processing media. Try again when the current job finishes."
                )
            job = CaptureStatus(id=uuid4(), project_id=project, kind=request.kind)
            event = Event()
            worker = Thread(
                target=self._work, args=(store, job, request, event), daemon=True
            )
            self.jobs[job.id] = job
            self.active = (job.id, event, worker)
            try:
                worker.start()
            except RuntimeError as error:
                self.active = None
                del self.jobs[job.id]
                heavy_work.release()
                raise InvalidEdit("Could not start capture.") from error
            del self.approvals[approval]
            if len(self.jobs) > 64:
                self.jobs.pop(next(iter(self.jobs)))
            return job

    def _update(self, job: UUID, **changes) -> None:
        with self.lock:
            self.jobs[job] = self.jobs[job].model_copy(update=changes)

    def get(self, project: UUID, job: UUID) -> CaptureStatus:
        with self.lock:
            status = self.jobs.get(job)
            if status is None or status.project_id != project:
                raise ExportNotFound("Website capture not found.")
            return status

    def cancel(self, project: UUID, job: UUID) -> CaptureStatus:
        status = self.get(project, job)
        with self.lock:
            if self.active and self.active[0] == job:
                self.active[1].set()
            return status

    def shutdown(self) -> None:
        with self.lock:
            active = self.active
            if active:
                active[1].set()
        if active:
            active[2].join(timeout=12)

    def _work(
        self,
        store: ProjectStore,
        job: CaptureStatus,
        request: CaptureRequest,
        event: Event,
    ) -> None:
        started = monotonic()
        control = RenderControl(request.mode, event)

        def report(stage, progress):
            control.check()
            self._update(job.id, status="running", stage=stage, progress=progress)

        async def run(work):
            task = asyncio.create_task(run_capture(request, work, self.ffmpeg, report))
            try:
                while not task.done():
                    control.check()
                    await asyncio.wait((task,), timeout=0.12)
                return task.result()
            finally:
                if not task.done():
                    task.cancel()
                    with suppress(asyncio.CancelledError, RenderFailed):
                        await task

        try:
            store.load(job.project_id)
            with TemporaryDirectory(prefix="reelio-capture-") as directory:
                work = Path(directory)
                control.check(work)
                control.check_memory()
                paths, brand = asyncio.run(run(work))
                report("Saving project assets", 90)
                assets = store.import_generated(job.project_id, paths, control.check)
            self._update(
                job.id,
                status="succeeded",
                stage="Complete",
                progress=100,
                assets=tuple(asset.id for asset in assets),
                brand=brand,
            )
        except RenderCancelled:
            self._update(job.id, status="cancelled", stage="Cancelled")
        except (RenderFailed, ProjectError, ValueError) as error:
            self._update(job.id, status="failed", stage="Failed", error=str(error))
        except Exception:
            logger.exception("Website capture failed")
            self._update(
                job.id,
                status="failed",
                stage="Failed",
                error="Website capture could not finish.",
            )
        finally:
            with self.lock:
                self.active = None
                status = self.jobs[job.id].status
                heavy_work.release()
            log_job_result("capture", job.id, status, monotonic() - started)

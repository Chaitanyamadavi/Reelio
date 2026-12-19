"""Admission and durable transitions for a single leased Reelio instance."""

import logging
import os
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from threading import Condition, Event, Thread
from time import monotonic, time
from uuid import UUID, uuid5

from reelio_core.errors import EditConflict, InvalidEdit, ProjectError
from reelio_core.resources import heavy_work
from reelio_render.control import PROFILES
from reelio_render.errors import RenderFailed

from .models import Artifact, Resources, Run, Task, TaskState, Workflow
from .repository import ARTIFACT, Journal

LOG = logging.getLogger(__name__)
MEDIA = {"analyze", "render", "export"}
MAX_WORKERS = 4


@dataclass(frozen=True)
class Capacity:
    cpu: int
    ram_mib: int
    gpu_mib: int


def available(gpu=False):
    cpu = (
        len(os.sched_getaffinity(0))
        if hasattr(os, "sched_getaffinity")
        else os.cpu_count() or 1
    )
    ram = 512
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                ram = int(line.split()[1]) // 1024
                break
    except OSError:
        if hasattr(os, "sysconf"):
            try:
                ram = (
                    os.sysconf("SC_AVPHYS_PAGES")
                    * os.sysconf("SC_PAGE_SIZE")
                    // 1024**2
                )
            except (ValueError, OSError):
                pass
    vram = 0
    if gpu:
        try:
            result = subprocess.check_output(
                [
                    "nvidia-smi",
                    "--id=0",
                    "--query-gpu=memory.free",
                    "--format=csv,noheader,nounits",
                ],
                timeout=2,
                text=True,
                stderr=subprocess.DEVNULL,
            )
            vram = int(result.strip())
        except (ValueError, OSError, subprocess.SubprocessError):
            pass
    return Capacity(cpu, ram, vram)


def requirements(task):
    r = task.resources
    mode = getattr(task.action, "mode", "eco")
    media = task.action.kind in MEDIA
    return Resources(
        cpu=max(r.cpu, PROFILES[mode].threads if media else 1),
        ram_mib=max(r.ram_mib, (256 if mode == "eco" else 384) if media else 1),
        gpu_mib=r.gpu_mib,
    )


class Busy(Exception):
    """A legacy media worker acquired the slot between admission and start."""


@dataclass
class Worker:
    resources: Resources
    media: bool
    stop: Event
    deadline: float
    timed_out: bool = False


@dataclass
class Context:
    run: Run
    task: Task
    stop: Event
    journal: Journal
    report: Callable[[str, int], None]

    @property
    def token(self):
        return uuid5(self.run.id, self.task.id)

    @property
    def inputs(self):
        return [self.run.tasks[key].artifact for key in self.task.needs]

    def check(self):
        if self.stop.is_set():
            raise InterruptedError("Task interrupted.")


class Scheduler:
    def __init__(
        self,
        store,
        execute: Callable[[Context], tuple[Artifact, bool]],
        capacity=available,
    ):
        self.store = store
        self.execute = execute
        self.capacity = capacity
        self._gpu_check = 0
        self._gpu_free = 0
        self.journal = Journal(store.root)
        self.lock = Condition()
        self.active: dict[UUID, Run] = {}
        self.workers: dict[tuple[UUID, str], Worker] = {}
        self.closing = False
        self.pool = ThreadPoolExecutor(MAX_WORKERS, thread_name_prefix="workflow-task")
        self._recover()
        self.thread = Thread(
            target=self._schedule, name="workflow-scheduler", daemon=True
        )
        self.thread.start()

    def _recover(self):
        for run in self.journal.unfinished():
            cancelling = run.status == "cancelling"
            changed = False
            for state in run.tasks.values():
                if state.status == "running":
                    state.status = "pending"
                    state.message = "Interrupted during execution"
                    changed = True
                if cancelling and state.status != "succeeded":
                    state.status = "cancelled"
            if run.status in ("running", "pausing", "cancelling") or changed:
                run.status = "cancelled" if cancelling else "interrupted"
                self.journal.save(run, "Recovered after server restart")

    def start(self, project: UUID, workflow: Workflow):
        with self.lock:
            old = self.journal.lookup(project, workflow.request_id)
            if old:
                if old.workflow != workflow:
                    raise EditConflict(
                        "This workflow request ID already has a different definition."
                    )
                return old
            self.store.export_snapshot(project, workflow.revision)
            now = time()
            run = Run(
                project_id=project,
                workflow=workflow,
                tasks={t.id: TaskState() for t in workflow.tasks},
                created_at=now,
                updated_at=now,
            )
            self.journal.save(run, "Workflow submitted")
            self.active[run.id] = run
            self.lock.notify_all()
            return run.model_copy(deep=True)

    def control(self, project, identifier, command, task_id=None):
        with self.lock:
            run = self.journal.get(project, identifier)
            run = self.active.get(identifier, run)
            if command == "approve":
                state = run.tasks.get(task_id)
                if (
                    run.status not in ("running", "approval")
                    or not state
                    or state.status != "approval"
                ):
                    raise EditConflict("This task is not waiting for approval.")
                state.approved = True
                state.status = "pending"
                state.message = "Approved in editor"
                run.status = "running"
                self.journal.save(run, state.message, task_id)
            elif command == "pause" and run.status in ("running", "approval"):
                run.status = "pausing"
            elif command == "cancel" and run.status not in (
                "succeeded",
                "cancelled",
                "cancelling",
            ):
                run.status = "cancelling"
                for (rid, _), worker in self.workers.items():
                    if rid == identifier:
                        worker.stop.set()
            elif command == "resume" and run.status in (
                "interrupted",
                "paused",
                "failed",
            ):
                if any(rid == identifier for rid, _ in self.workers):
                    raise EditConflict("Wait for the previous workers to stop.")
                for state in run.tasks.values():
                    if state.status == "failed":
                        state.status = "pending"
                        state.failures = 0
                        state.retry_at = 0
                run.status = "running"
            else:
                raise EditConflict(f"Cannot {command} a {run.status} workflow.")
            if command != "approve":
                self.journal.save(run, f"Requested {command}")
            self.active[identifier] = run
            self.lock.notify_all()
            return run.model_copy(deep=True)

    def shutdown(self):
        with self.lock:
            self.closing = True
            for worker in self.workers.values():
                worker.stop.set()
            self.lock.notify_all()
        self.thread.join()
        self.pool.shutdown(wait=True)
        with self.lock:
            self._recover()
            self.active.clear()

    def _schedule(self):
        while True:
            with self.lock:
                if self.closing:
                    return
                try:
                    for worker in self.workers.values():
                        if monotonic() >= worker.deadline:
                            worker.timed_out = True
                            worker.stop.set()
                    for run in list(self.active.values()):
                        self._advance(run)
                except Exception:
                    LOG.exception("Could not advance workflow journal")
                self.lock.wait(0.1 if self.active else None)

    def _advance(self, run):
        count = sum(rid == run.id for rid, _ in self.workers)
        if run.status != "running":
            if count:
                return
            if run.status == "pausing":
                run.status = "paused"
            if run.status == "cancelling":
                run.status = "cancelled"
                for state in run.tasks.values():
                    if state.status not in ("succeeded", "failed"):
                        state.status = "cancelled"
            self.journal.save(run, run.status.capitalize())
            del self.active[run.id]
            return
        if all(s.status == "succeeded" for s in run.tasks.values()):
            run.status = "succeeded"
            self.journal.save(run, "Workflow completed")
            del self.active[run.id]
            return
        ready = False
        for task in run.workflow.tasks:
            state = run.tasks[task.id]
            if state.status not in ("pending", "retry") or any(
                run.tasks[n].status != "succeeded" for n in task.needs
            ):
                continue
            if task.gated and not state.approved:
                state.status = "approval"
                state.message = "Waiting for editor approval"
                self.journal.save(run, state.message, task.id)
                continue
            ready = True
            if (
                state.retry_at > time()
                or count >= run.workflow.parallelism
                or len(self.workers) >= MAX_WORKERS
            ):
                continue
            required = requirements(task)
            media = task.action.kind in MEDIA
            waiting = self._waiting(required, media)
            if waiting:
                if state.message != waiting:
                    state.message = waiting
                    self.journal.save(run, waiting, task.id)
                state.retry_at = time() + 1
                continue
            worker = Worker(required, media, Event(), monotonic() + task.timeout_s)
            state.status = "running"
            state.attempts += 1
            state.progress = 0
            state.message = f"Started attempt {state.attempts}"
            self.journal.save(run, state.message, task.id)
            self.workers[run.id, task.id] = worker
            count += 1
            self.pool.submit(self._work, run, task, worker)
        if (
            not count
            and not ready
            and any(s.status == "approval" for s in run.tasks.values())
        ):
            run.status = "approval"
            self.journal.save(run, "Waiting for approval")
            del self.active[run.id]

    def _waiting(self, required, media):
        if media and (
            heavy_work.locked() or any(w.media for w in self.workers.values())
        ):
            return "Waiting for the media worker"
        # Probe the driver at most once per second across queued tasks.
        probe = required.gpu_mib > 0 and monotonic() >= self._gpu_check
        free = self.capacity(probe)
        if probe:
            self._gpu_free = free.gpu_mib
            self._gpu_check = monotonic() + 1
        for name, label in (
            ("cpu", "CPU"),
            ("ram_mib", "RAM"),
            ("gpu_mib", "GPU memory"),
        ):
            reserved = sum(getattr(w.resources, name) for w in self.workers.values())
            limit = self._gpu_free if name == "gpu_mib" else getattr(free, name)
            if reserved + getattr(required, name) > limit:
                return f"Waiting for {label}"
        return None

    def _work(self, run: Run, task: Task, worker: Worker):
        state = run.tasks[task.id]

        def report(message, progress):
            with self.lock:
                progress = max(state.progress, min(99, int(progress)))
                if state.progress != progress or state.message != message:
                    state.progress = progress
                    state.message = message
                    self.journal.save(run, message, task.id)

        error = None
        result = None
        cached = False
        try:
            ctx = Context(run, task, worker.stop, self.journal, report)
            ctx.check()
            value, cached = self.execute(ctx)
            artifact = ARTIFACT.validate_python(value)
            if artifact.kind != task.action.kind:
                raise InvalidEdit("Unexpected artifact type from workflow executor.")
            result = artifact
        except Exception as exc:
            error = exc
            if not isinstance(
                exc, (ProjectError, Busy, RenderFailed, InterruptedError)
            ):
                LOG.exception("Workflow task failed")
        finished = monotonic()
        with self.lock:
            worker.timed_out |= finished >= worker.deadline
            del self.workers[run.id, task.id]
            if result is not None and (
                not worker.timed_out or task.action.kind in ("edit", "export")
            ):
                # A committed mutation wins a race with cancellation.
                state.artifact = result
                state.status = "succeeded"
                state.progress = 100
                state.cached = cached
                state.message = "Cache hit" if cached else "Checkpoint saved"
            elif run.status == "cancelling":
                state.status = "cancelled"
                state.message = "Cancelled"
            elif self.closing:
                state.status = "pending"
                state.message = "Interrupted by shutdown"
            elif isinstance(error, Busy) and not worker.timed_out:
                state.status = "pending"
                state.retry_at = time() + 1
                state.message = "Waiting for the media worker"
            else:
                state.failures += 1
                state.message = (
                    "Task timed out"
                    if worker.timed_out
                    else str(error)[:300]
                    if isinstance(error, (ProjectError, RenderFailed))
                    else "Task execution failed"
                )
                if state.failures < task.retry.max_attempts and (
                    worker.timed_out
                    or not isinstance(error, (InvalidEdit, EditConflict))
                ):
                    state.status = "retry"
                    state.retry_at = time() + task.retry.backoff_s * 2 ** (
                        state.failures - 1
                    )
                else:
                    state.status = "failed"
                    run.status = "failed"
            self.journal.save(run, state.message, task.id)
            self.lock.notify_all()

import json
import logging
import os
from collections import deque
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from time import monotonic, sleep, time_ns

from reelio_core.errors import EditConflict, ExportNotFound, InvalidEdit, ProjectError
from reelio_core.resources import heavy_work
from reelio_render.control import RenderControl, render_control
from reelio_render.errors import RenderFailed
from reelio_render.ffmpeg import _run, build_plan

from .models import Batch, BatchItem, BatchPage, BatchRequest, output_layout
from .production import check_footage

logger = logging.getLogger(__name__)


class BatchExports:
    def __init__(self):
        self.lock = Lock()
        self.pending = deque()
        self.tracked = set()
        self.worker = None
        self.stopping = Event()
        self.current = None

    @staticmethod
    def _load(repo, identifier, db=None):
        if db is None:
            with repo.connect() as connection:
                return BatchExports._load(repo, identifier, connection)
        row = db.execute(
            "SELECT * FROM exports WHERE id=?", (str(identifier),)
        ).fetchone()
        if not row:
            raise ExportNotFound("Shorts batch not found.")
        return Batch.model_validate_json(row["data"])

    @staticmethod
    def _save(repo, batch, db):
        db.execute(
            "UPDATE exports SET data=? WHERE id=?",
            (batch.model_dump_json(), str(batch.id)),
        )

    def _enqueue(self, store, repo, render_jobs, identifier):
        key = (repo.path, identifier)
        if key in self.tracked:
            return
        self.pending.append((store, repo, render_jobs, identifier))
        self.tracked.add(key)
        if self.worker is None or not self.worker.is_alive():
            self.stopping.clear()
            self.worker = Thread(target=self._process, daemon=True)
            self.worker.start()

    def start(self, store, repo, render_jobs, request: BatchRequest):
        with self.lock, repo.connect(write=True) as db:
            existing = db.execute(
                "SELECT * FROM exports WHERE id=?", (str(request.request_id),)
            ).fetchone()
            if existing:
                if existing["payload"] != request.model_dump_json():
                    raise EditConflict(
                        "This batch request ID already belongs to different settings."
                    )
                return self._recover(
                    store, repo, Batch.model_validate_json(existing["data"]), db
                )
            if len({item.project_id for item in request.items}) != len(request.items):
                raise InvalidEdit("Choose each short once per batch.")
            items = []
            for item in request.items:
                linked = db.execute(
                    "SELECT data FROM shorts WHERE id=?", (str(item.project_id),)
                ).fetchone()
                if not linked:
                    raise InvalidEdit(
                        "A selected short was not generated from this project."
                    )
                source = store.export_snapshot(item.project_id, item.revision)
                default_thumbnail = BatchItem.model_fields["thumbnail"].default
                draft = json.loads(linked[0])
                if draft.get("minimum_us"):
                    check_footage(build_plan(source))
                created = BatchItem(
                    minimum_us=draft.get("minimum_us", 0),
                    layout=None
                    if item.format == "vertical" and source.timeline.production
                    else draft.get("layouts", {}).get(item.format),
                    project_id=item.project_id,
                    revision=item.revision,
                    name=item.name or source.name,
                    format=item.format,
                    thumbnail=item.thumbnail
                    or bool(draft["output"].get("thumbnail", default_thumbnail)),
                )
                items.append(created)
            batch = Batch(
                id=request.request_id,
                project_id=repo.project_id,
                mode=request.mode,
                items=tuple(items),
            )
            db.execute(
                "INSERT INTO exports VALUES (?,?,?,?)",
                (
                    str(batch.id),
                    time_ns(),
                    request.model_dump_json(),
                    batch.model_dump_json(),
                ),
            )
            db.commit()
            self._enqueue(store, repo, render_jobs, batch.id)
            return batch

    def _recover(self, store, repo, batch, db):
        if (repo.path, batch.id) in self.tracked:
            return batch
        changes = []
        for item in batch.items:
            if item.status in {"queued", "running"}:
                if item.export_id and self._path(store, item).is_file():
                    item = item.model_copy(
                        update={
                            "status": "succeeded",
                            "progress": 100,
                            "stage": "Complete",
                        }
                    )
                else:
                    item = item.model_copy(
                        update={"status": "interrupted", "stage": "Retry to resume"}
                    )
            changes.append(item)
        recovered = batch.model_copy(update={"items": tuple(changes)})
        if recovered != batch:
            self._save(repo, recovered, db)
        return recovered

    def get(self, store, repo, identifier):
        with self.lock, repo.connect(write=True) as db:
            return self._recover(store, repo, self._load(repo, identifier, db), db)

    def page(self, store, repo, offset, limit):
        with self.lock, repo.connect(write=True) as db:
            rows = db.execute(
                "SELECT data FROM exports ORDER BY sequence DESC LIMIT ? OFFSET ?",
                (limit + 1, offset),
            ).fetchall()
            return BatchPage(
                items=tuple(
                    self._recover(store, repo, Batch.model_validate_json(row[0]), db)
                    for row in rows[:limit]
                ),
                next_offset=offset + limit if len(rows) > limit else None,
            )

    def _update(self, repo, identifier, index, **changes):
        with repo.connect(write=True) as db:
            batch = self._load(repo, identifier, db)
            current = batch.items[index]
            if current.status == "cancelled":
                return current
            items = list(batch.items)
            items[index] = current.model_copy(update=changes)
            self._save(repo, batch.model_copy(update={"items": tuple(items)}), db)
            return items[index]

    def retry(self, store, repo, render_jobs, identifier, child):
        with self.lock, repo.connect(write=True) as db:
            batch = self._recover(store, repo, self._load(repo, identifier, db), db)
            if child and child not in {item.project_id for item in batch.items}:
                raise ExportNotFound("That short is not in this batch.")
            if (
                self.current
                and self.current[:2] == (repo.path, identifier)
                and self.current[3].is_set()
                and (child is None or child == self.current[2])
            ):
                raise EditConflict(
                    "Wait for the current short to finish cancelling before retrying."
                )
            eligible = {"failed", "cancelled", "interrupted"}
            items = [
                item.model_copy(
                    update={
                        "status": "queued",
                        "export_id": None,
                        "error": None,
                        "stage": "Queued",
                        "progress": 0,
                    }
                )
                if item.status in eligible
                and (child is None or item.project_id == child)
                else item
                for item in batch.items
            ]
            update = batch.model_copy(update={"items": tuple(items)})
            self._save(repo, update, db)
            db.commit()
            if any(item.status == "queued" for item in items):
                self._enqueue(store, repo, render_jobs, identifier)
            return update

    def cancel(self, repo, render_jobs, identifier, child):
        with self.lock, repo.connect(write=True) as db:
            batch = self._load(repo, identifier, db)
            if child and child not in {item.project_id for item in batch.items}:
                raise ExportNotFound("That short is not in this batch.")
            items = []
            for item in batch.items:
                if item.status in {"queued", "running", "interrupted"} and (
                    child is None or item.project_id == child
                ):
                    if self.current and self.current[:3] == (
                        repo.path,
                        identifier,
                        item.project_id,
                    ):
                        event = self.current[3]
                        event.set()
                        if item.export_id:
                            render_jobs.cancel(item.project_id, item.export_id)
                    item = item.model_copy(
                        update={"status": "cancelled", "stage": "Cancelled"}
                    )
                items.append(item)
            updated = batch.model_copy(update={"items": tuple(items)})
            self._save(repo, updated, db)
            return updated

    def shutdown(self):
        with self.lock:
            self.stopping.set()
            if self.current:
                self.current[3].set()
            worker = self.worker
            self.pending.clear()
        if worker:
            worker.join(timeout=12)
        with self.lock:
            self.tracked.clear()

    def _process(self):
        while True:
            with self.lock:
                if self.stopping.is_set() or not self.pending:
                    self.worker = None
                    return
                store, repo, exports, identifier = self.pending.popleft()
            try:
                self._run_batch(store, repo, exports, identifier)
            except Exception:
                logger.exception("Could not update a clipping batch")
            finally:
                with self.lock:
                    key = (repo.path, identifier)
                    if not self.stopping.is_set() and any(
                        item.status == "queued"
                        for item in self._load(repo, identifier).items
                    ):
                        self.pending.append((store, repo, exports, identifier))
                        self.tracked.add(key)
                    else:
                        self.tracked.discard(key)

    def _run_batch(self, store, repo, exports, identifier):
        initial = self._load(repo, identifier)
        while not self.stopping.is_set():
            with self.lock:
                batch = self._load(repo, identifier)
                target = next(
                    (
                        (index, item)
                        for index, item in enumerate(batch.items)
                        if item.status == "queued"
                    ),
                    None,
                )
                if target is None:
                    return
                index, item = target
                event = Event()
                self.current = repo.path, identifier, item.project_id, event
                self._update(
                    repo,
                    identifier,
                    index,
                    status="running",
                    stage="Waiting for render slot",
                )
            job = None
            try:
                while not event.is_set():
                    store.export_snapshot(item.project_id, item.revision)
                    try:
                        with self.lock:
                            if event.is_set():
                                break
                            job = exports.start(
                                store,
                                item.project_id,
                                item.revision,
                                mode=initial.mode,
                                minimum_us=item.minimum_us,
                                original_frame=item.format == "original",
                                layout=output_layout(item.format, item.layout),
                            )
                            self._update(
                                repo,
                                identifier,
                                index,
                                export_id=job.id,
                                stage="Preparing export",
                            )
                    except EditConflict as error:
                        if not any(
                            message in str(error)
                            for message in ("already running", "processing media")
                        ):
                            raise
                        event.wait(0.35)
                        continue
                    break
                if job is None:
                    continue
                current = job
                cancel_sent = False
                while current.status in {"queued", "running"}:
                    if cancel_sent:
                        sleep(0.15)
                    elif event.wait(0.2):
                        exports.cancel(item.project_id, job.id)
                        cancel_sent = True
                    current = exports.get(item.project_id, job.id)
                    self._update(
                        repo,
                        identifier,
                        index,
                        stage=current.stage,
                        progress=current.progress,
                    )
                thumbnail_url = None
                if (
                    item.thumbnail
                    and current.status == "succeeded"
                    and not event.is_set()
                ):
                    try:
                        self._thumbnail(
                            store, exports, item, job.id, initial.mode, event
                        )
                        thumbnail_url = f"/api/projects/{repo.project_id}/clipping/batches/{identifier}/{item.project_id}/thumbnail"
                    except (RenderFailed, OSError) as error:
                        self._update(
                            repo,
                            identifier,
                            index,
                            status="succeeded",
                            progress=100,
                            stage="Video complete",
                            error=f"Thumbnail unavailable. {error}",
                        )
                        continue
                self._update(
                    repo,
                    identifier,
                    index,
                    status=current.status,
                    progress=current.progress,
                    stage="Complete"
                    if current.status == "succeeded"
                    else current.status.capitalize(),
                    error=current.error,
                    thumbnail_url=thumbnail_url,
                )
            except (ProjectError, RenderFailed) as error:
                self._update(
                    repo,
                    identifier,
                    index,
                    status="failed",
                    stage="Export failed",
                    error=str(error),
                )
            except Exception:
                logger.exception("Short export failed")
                self._update(
                    repo,
                    identifier,
                    index,
                    status="failed",
                    stage="Export failed",
                    error="The short could not be exported.",
                )
            finally:
                with self.lock:
                    self.current = None

    @staticmethod
    def _path(store, item):
        return store.exports_directory(item.project_id) / f"{item.export_id}.mp4"

    def video(self, store, repo, identifier, child, thumbnail=False):
        batch = self.get(store, repo, identifier)
        item = next((item for item in batch.items if item.project_id == child), None)
        if not item or not item.export_id or item.status != "succeeded":
            raise ExportNotFound("This output is not ready.")
        path = self._path(store, item)
        if thumbnail:
            path = path.with_suffix(".jpg")
        if path.is_symlink() or not path.is_file():
            raise ExportNotFound("The saved export is unavailable.")
        return path, item.name

    def _thumbnail(self, store, exports, item, job_id, mode, event):
        video = self._path(store, item.model_copy(update={"export_id": job_id}))
        control = RenderControl(mode, event)
        while not heavy_work.acquire(timeout=0.25):
            control.check()
        token = render_control.set(control)
        try:
            with TemporaryDirectory(
                prefix=".thumbnail-", dir=video.parent
            ) as directory:
                output = Path(directory) / "poster.jpg"
                _run(
                    exports.ffmpeg,
                    [
                        "-ss",
                        "1",
                        "-i",
                        str(video),
                        "-an",
                        "-frames:v",
                        "1",
                        "-vf",
                        "scale=540:-2",
                        "-threads",
                        "1",
                        "-update",
                        "1",
                        str(output),
                    ],
                    monotonic() + 20,
                )
                control.check()
                os.replace(output, video.with_suffix(".jpg"))
        finally:
            render_control.reset(token)
            heavy_work.release()

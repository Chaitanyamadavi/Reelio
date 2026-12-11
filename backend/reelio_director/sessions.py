import hashlib
import logging
from collections.abc import Callable
from os import link
from pathlib import Path
from secrets import token_urlsafe
from statistics import mean
from threading import Event, RLock, Thread
from time import monotonic
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from pydantic import Field

from reelio_clipping.models import BatchRequest, ExportItem, Produce, Short
from reelio_clipping.repository import Repository
from reelio_core.errors import EditConflict, ExportNotFound, InvalidEdit
from reelio_core.resources import heavy_work
from reelio_core.scene import timeline_end
from reelio_core.schema import SchemaV1
from reelio_core.store import write_document
from reelio_render.control import RenderCancelled, RenderControl, render_control
from reelio_render.jobs import output_identity, render_input_key

from .models import (
    CreativeBrief,
    Feedback,
    Format,
    Profile,
    Reference,
    Render,
    Status,
    StyleComparison,
)
from .plans import (
    EditAction,
    Plan,
    RenderAction,
    Style,
    output_settings,
    preflight,
    simulate_edit,
    timeline_findings,
    validate_brief,
)
from .reference import (
    REFERENCE_NOTES,
    analyze_reference,
    compatibility,
    inspect_render,
    reference_profile,
)

logger = logging.getLogger(__name__)
ACTIVE = {"queued", "running"}
MAX_VERSIONS = 12


class Receipt(SchemaV1):
    stage_id: UUID
    status: Literal["waiting", "running", "succeeded", "failed", "cancelled"] = (
        "waiting"
    )
    approved: bool = False
    progress: int = 0
    revision: int | None = None
    shorts: tuple[Short, ...] = ()
    candidates: tuple[UUID, ...] = ()
    candidate_revision: int | None = None
    analysis_id: UUID | None = None
    batch_id: UUID | None = None
    render_id: UUID | None = None
    detail: str = ""
    wall_s: float = 0


class Version(SchemaV1):
    plan: Plan
    status: Status = "draft"
    receipts: tuple[Receipt, ...]
    detail: str = ""
    cursor_revision: int
    wall_s: float = 0


class Session(SchemaV1):
    id: UUID = Field(default_factory=uuid4)
    project_id: UUID
    revision: int = 0
    brief: CreativeBrief
    versions: tuple[Version, ...] = ()
    renders: tuple[Render, ...] = ()
    feedback: tuple[Feedback, ...] = ()
    finalized: bool = False

    @property
    def current(self):
        if not self.versions:
            raise InvalidEdit("Create an editing plan for this session first.")
        return self.versions[-1]


class SessionItem(SchemaV1):
    id: UUID
    objective: str
    revision: int
    status: Status
    versions: int


class State(SchemaV1):
    session_id: UUID
    revision: int
    plan_id: UUID | None
    version: int
    status: Status
    receipts: tuple[Receipt, ...] = ()
    renders: tuple[Render, ...] = ()
    detail: str = ""
    wall_s: float = 0


def read_document(model, path, message):
    if path.is_symlink() or not path.is_file():
        raise ExportNotFound(message)
    return model.model_validate_json(path.read_bytes())


class Director:
    def __init__(self, *, transcripts, analyses, batches, clipping, ffmpeg, ffprobe):
        self.transcripts = transcripts
        self.analyses = analyses
        self.batches = batches
        self.clipping = clipping
        self.ffmpeg = ffmpeg
        self.ffprobe = ffprobe
        self.lock = RLock()
        self.worker: tuple[UUID, Event, Thread] | None = None
        self.reference_worker: tuple[UUID, Event, Thread] | None = None
        self.grants: dict[str, tuple[float, tuple]] = {}

    @staticmethod
    def _owned(path: Path, *, create: bool = False):
        if path.is_symlink() or path.resolve() != path:
            raise InvalidEdit("The Director storage directory is invalid.")
        if create:
            path.mkdir(exist_ok=True, parents=True)
        return path

    def _path(self, store, project, session, *, create=False):
        root = self._owned(
            store.director_directory(project) / "sessions", create=create
        )
        return root / f"{session}.json"

    def _save(self, store, session):
        write_document(
            session, self._path(store, session.project_id, session.id, create=True)
        )
        return session

    def load(self, store, project, session):
        with self.lock:
            saved = read_document(
                Session,
                self._path(store, project, session),
                "Director session not found.",
            )
            if (
                saved.versions
                and saved.current.status in ACTIVE
                and not (self.worker and self.worker[0] == session)
            ):
                return self._replace_version(
                    saved,
                    status="interrupted",
                    detail="The local worker stopped. Resume to continue from saved receipts.",
                )
            return saved

    def list(self, store, project, offset, limit):
        root = self._path(store, project, uuid4()).parent
        paths = sorted(
            (path for path in root.glob("*.json") if not path.is_symlink()),
            key=lambda path: path.stat().st_mtime_ns,
            reverse=True,
        )
        result = []
        for path in paths[offset : offset + limit]:
            session = self.load(store, project, UUID(path.stem))
            result.append(
                SessionItem(
                    id=session.id,
                    objective=session.brief.objective,
                    revision=session.revision,
                    status=self.state(session).status,
                    versions=len(session.versions),
                )
            )
        return tuple(result)

    def create(self, store, project, brief):
        validate_brief(store.load(project), brief)
        with self.lock:
            root = self._path(store, project, uuid4()).parent
            if sum(1 for _ in root.glob("*.json")) >= 100:
                raise InvalidEdit(
                    "This project has reached the 100 session limit. Use an existing session."
                )
            return self._save(store, Session(project_id=project, brief=brief))

    @staticmethod
    def state(session, *, reports=True):
        current = session.versions[-1] if session.versions else None
        return State(
            session_id=session.id,
            revision=session.revision,
            plan_id=current.plan.id if current else None,
            version=len(session.versions),
            status="finalized"
            if session.finalized
            else current.status
            if current
            else "draft",
            receipts=current.receipts if current else (),
            renders=session.renders
            if reports
            else tuple(
                item.model_copy(update={"report": None, "findings": ()})
                for item in session.renders
            ),
            detail=current.detail if current else "",
            wall_s=current.wall_s if current else 0,
        )

    @staticmethod
    def _replace_version(session, **data):
        version = session.current.model_copy(update=data)
        return session.model_copy(
            update={"versions": (*session.versions[:-1], version)}
        )

    @staticmethod
    def _check(saved, revision):
        if saved.revision != revision:
            raise EditConflict(
                "The Director session changed. Read its latest revision and retry."
            )
        if saved.finalized:
            raise EditConflict("This Director session is finalized.")
        if saved.versions and saved.current.status in ACTIVE:
            raise EditConflict(
                "Wait for the active plan or cancel it before changing the session."
            )

    def brief(self, store, project, session, revision, brief):
        with self.lock:
            saved = self.load(store, project, session)
            self._check(saved, revision)
            validate_brief(store.load(project), brief)
            if saved.versions and saved.current.status in {
                "draft",
                "approval",
                "interrupted",
                "cancelled",
                "failed",
            }:
                saved = self._replace_version(
                    saved,
                    status="failed",
                    detail="The brief changed. Validate a new plan for this session.",
                )
            return self._save(
                store,
                saved.model_copy(update={"brief": brief, "revision": revision + 1}),
            )

    def install(
        self, store, project, session, revision, plan, feedback: Feedback | None = None
    ):
        with self.lock:
            saved = self.load(store, project, session)
            if saved.versions and saved.current.plan == plan:
                return saved
            self._check(saved, revision)
            if any(entry.plan.id == plan.id for entry in saved.versions):
                raise InvalidEdit("Use a new plan ID for a revision.")
            if len(saved.versions) >= MAX_VERSIONS:
                raise InvalidEdit(
                    "This session has 12 plan versions. Create a new session to continue refining."
                )
            if (
                feedback
                and feedback.preview_id
                and not any(
                    record.id == feedback.preview_id
                    and record.preview
                    and record.report
                    for record in saved.renders
                )
            ):
                raise InvalidEdit(
                    "Select an inspected preview from this session for the feedback."
                )
            result = self.validate(store, project, plan)
            if not result.valid:
                detail = next(
                    item.message for item in result.findings if item.level == "error"
                )
                if result.revision != result.expected_revision:
                    raise EditConflict(detail)
                raise InvalidEdit(detail)
            version = Version(
                plan=plan,
                cursor_revision=plan.target_revision,
                receipts=tuple(Receipt(stage_id=stage.id) for stage in plan.stages),
            )
            return self._save(
                store,
                saved.model_copy(
                    update={
                        "versions": (*saved.versions, version),
                        "revision": revision + 1,
                        "brief": plan.brief,
                        "feedback": (*saved.feedback, feedback)
                        if feedback
                        else saved.feedback,
                    }
                ),
            )

    def validate(self, store, project, plan):
        snapshot = store.project_snapshot(project)
        return preflight(
            snapshot.project, snapshot.revision, plan, store, self.transcripts
        )

    def mint(self, binding):
        with self.lock:
            now = monotonic()
            self.grants = {
                token: item for token, item in self.grants.items() if item[0] > now
            }
            if len(self.grants) >= 100:
                raise EditConflict("Too many outstanding approvals. Retry shortly.")
            token = token_urlsafe(32)
            self.grants[token] = (now + 180, binding)
            return token

    def _consume(self, token, binding):
        grant = self.grants.get(token)
        if not grant or grant[0] <= monotonic() or grant[1] != binding:
            raise InvalidEdit(
                "Use a fresh one-time approval from the Reelio editor for this request."
            )
        del self.grants[token]

    def approve(self, store, project, session, stage, token):
        with self.lock:
            saved = self.load(store, project, session)
            current = saved.current
            index = next(
                (
                    i
                    for i, receipt in enumerate(current.receipts)
                    if receipt.stage_id == stage
                ),
                None,
            )
            if (
                current.status != "approval"
                or index is None
                or not current.plan.stages[index].approval
            ):
                raise EditConflict("The selected stage is not waiting for approval.")
            receipt = current.receipts[index]
            if receipt.approved or any(
                item.status != "succeeded" for item in current.receipts[:index]
            ):
                raise EditConflict("Only the next pending stage can be approved.")
            self._consume(token, ("stage", project, session, current.plan.id, stage))
            return self.state(self._receipt(store, saved, index, approved=True))

    def approve_grant(self, store, project, session, stage):
        with self.lock:
            current = self.load(store, project, session).current
            next_item = next(
                (item for item in current.receipts if item.status != "succeeded"), None
            )
            if (
                current.status != "approval"
                or next_item is None
                or next_item.stage_id != stage
                or next_item.approved
            ):
                raise EditConflict("The selected stage is not waiting for approval.")
            return self.mint(("stage", project, session, current.plan.id, stage))

    def _receipt(self, store, saved, index, **data):
        receipts = saved.current.receipts
        receipt = receipts[index].model_copy(update=data)
        cursor = (
            receipt.revision
            if receipt.status == "succeeded" and receipt.revision is not None
            else saved.current.cursor_revision
        )
        saved = self._replace_version(
            saved,
            receipts=(*receipts[:index], receipt, *receipts[index + 1 :]),
            cursor_revision=cursor,
        )
        return self._save(
            store, saved.model_copy(update={"revision": saved.revision + 1})
        )

    def _render(self, store, saved, record):
        records = tuple(item for item in saved.renders if item.id != record.id)
        if len(records) >= 24:
            raise InvalidEdit(
                "This session has reached its 24 render limit. Continue in a new session."
            )
        return self._save(
            store, saved.model_copy(update={"renders": (*records, record)})
        )

    def start(self, store, project, session, exports, plan_id, *, resume=False):
        with self.lock:
            saved = self.load(store, project, session)
            current = saved.current
            if current.plan.id != plan_id:
                raise EditConflict("Select the current plan version.")
            if (
                saved.finalized
                or current.status in {"succeeded", "finalized"}
                or current.status in ACTIVE
            ):
                return self.state(saved)
            if current.status != "draft" and not resume:
                raise EditConflict(
                    "Use resume to continue a paused or interrupted plan."
                )
            if saved.brief != current.plan.brief:
                raise EditConflict("The brief changed. Create a new plan.")
            waiting = next(
                (
                    i
                    for i, item in enumerate(current.receipts)
                    if item.status != "succeeded"
                ),
                None,
            )
            if (
                current.status == "approval"
                and waiting is not None
                and not current.receipts[waiting].approved
            ):
                return self.state(saved)
            if self.worker:
                raise EditConflict(
                    "A Director plan is already running. Retry after it pauses or completes."
                )
            if current.status == "draft":
                validation = self.validate(store, project, current.plan)
                if not validation.valid:
                    detail = next(
                        item.message
                        for item in validation.findings
                        if item.level == "error"
                    )
                    if validation.revision != validation.expected_revision:
                        raise EditConflict(detail)
                    raise InvalidEdit(detail)
            if current.status == "draft" and current.plan.stages[0].approval:
                return self.state(
                    self._save(
                        store,
                        self._replace_version(
                            saved,
                            status="approval",
                            detail=current.plan.stages[0].title,
                        ),
                    )
                )
            cancelled = Event()
            worker = Thread(
                target=self._run,
                args=(store, project, session, exports, cancelled),
                daemon=True,
            )
            saved = self._save(
                store, self._replace_version(saved, status="queued", detail="Queued")
            )
            self.worker = (session, cancelled, worker)
            try:
                worker.start()
            except RuntimeError:
                self.worker = None
                self._save(
                    store,
                    self._replace_version(
                        saved,
                        status="interrupted",
                        detail="The worker could not start.",
                    ),
                )
                raise
            return self.state(saved)

    def cancel(self, store, project, session):
        with self.lock:
            saved = self.load(store, project, session)
            if self.worker and self.worker[0] == session:
                self.worker[1].set()
            elif saved.current.status == "approval":
                saved = self._save(
                    store,
                    self._replace_version(
                        saved,
                        status="cancelled",
                        detail="Cancelled at approval checkpoint.",
                    ),
                )
            return self.state(saved)

    def finalize(self, store, project, session, revision):
        with self.lock:
            saved = self.load(store, project, session)
            if saved.finalized:
                return self.state(saved)
            self._check(saved, revision)
            if saved.current.status != "succeeded":
                raise EditConflict(
                    "Complete the active plan before finalizing the Director session."
                )
            return self.state(
                self._save(
                    store,
                    saved.model_copy(
                        update={"finalized": True, "revision": revision + 1}
                    ),
                )
            )

    def _run(self, store, project, session, exports, cancelled):
        index = None
        started = monotonic()
        try:
            with self.lock:
                saved = self.load(store, project, session)
                saved = self._save(
                    store,
                    self._replace_version(saved, status="running", detail="Starting"),
                )
                plan = saved.current.plan
            for i, stage in enumerate(plan.stages):
                with self.lock:
                    saved = self.load(store, project, session)
                    if saved.current.receipts[i].status == "succeeded":
                        continue
                    index = i
                    self._check_cancel(cancelled)
                    if stage.approval and not saved.current.receipts[i].approved:
                        self._save(
                            store,
                            self._replace_version(
                                saved,
                                status="approval",
                                detail=stage.title,
                                wall_s=saved.current.wall_s + monotonic() - started,
                            ),
                        )
                        self.worker = None
                        return
                    saved = self._receipt(
                        store,
                        saved,
                        i,
                        status="running",
                        detail=stage.title,
                        progress=0,
                    )
                stage_start = monotonic()

                def checkpoint(**data):
                    with self.lock:
                        current = self.load(store, project, session)
                        return self._receipt(store, current, i, **data)

                action = stage.action
                receipt = saved.current.receipts[i]
                expected = saved.current.cursor_revision
                key = uuid5(saved.id, f"{plan.id}:{stage.id}")
                if isinstance(action, EditAction):
                    revision = store.planned_edit_revision(project, key)
                    if revision is None:
                        revision = store.apply_planned_edit(
                            project,
                            expected,
                            key,
                            lambda current: (
                                simulate_edit(
                                    current, action, plan.brief, store, self.transcripts
                                ).timeline
                            ),
                        )
                    checkpoint(revision=revision)
                else:
                    if (
                        store.project_snapshot(project).revision != expected
                        and not receipt.render_id
                    ):
                        raise EditConflict(
                            "The timeline changed between stages. Review committed stages and revise the plan."
                        )
                    if isinstance(action, RenderAction):
                        self._render_stage(
                            store,
                            saved,
                            receipt,
                            action,
                            key,
                            exports,
                            cancelled,
                            checkpoint,
                        )
                    else:
                        self._shorts(
                            store,
                            saved,
                            receipt,
                            action,
                            key,
                            exports,
                            cancelled,
                            checkpoint,
                        )
                checkpoint(
                    status="succeeded",
                    detail="Completed",
                    progress=100,
                    wall_s=round(monotonic() - stage_start, 3),
                )
                index = None
            self._check_cancel(cancelled)
            status, detail = "succeeded", "All stages completed."
        except Exception as exc:
            status = (
                "cancelled"
                if cancelled.is_set() or isinstance(exc, RenderCancelled)
                else "failed"
            )
            detail = str(exc)[:500] if str(exc) else type(exc).__name__
            if status == "failed":
                logger.info("Director stage failed: %s", detail)
        with self.lock:
            try:
                saved = self.load(store, project, session)
                if index is not None:
                    saved = self._receipt(
                        store, saved, index, status=status, detail=detail
                    )
                self._save(
                    store,
                    self._replace_version(
                        saved,
                        status=status,
                        detail=detail,
                        wall_s=saved.current.wall_s + monotonic() - started,
                    ),
                )
            finally:
                self.worker = None

    @staticmethod
    def _check_cancel(event):
        if event.is_set():
            raise RenderCancelled("Director plan cancelled.")

    def _poll(
        self,
        event,
        get: Callable,
        cancel: Callable,
        active: Callable,
        *,
        observe=None,
        checkpoint=None,
    ):
        previous = None
        while True:
            current = get()
            if observe and active(current):
                detail, progress = observe(current)
                milestone = (detail, progress // 10 * 10)
                if milestone != previous:
                    checkpoint(detail=detail, progress=milestone[1])
                    previous = milestone
            if not active(current):
                self._check_cancel(event)
                return current
            if event.wait(0.25):
                cancel()
                self._check_cancel(event)

    def _render_stage(
        self, store, saved, receipt, action, key, exports, event, checkpoint
    ):
        project = saved.project_id
        revision = saved.current.cursor_revision
        expected = saved.brief.format
        if action.short_stage:
            source = next(
                item
                for item in saved.current.receipts
                if item.stage_id == action.short_stage
            )
            if action.short_index >= len(source.shorts):
                raise InvalidEdit(
                    "The selected short index is unavailable. Inspect generated shorts and revise the plan."
                )
            child = source.shorts[action.short_index]
            project, revision = child.project_id, child.revision
            expected = Format(
                aspect="9:16",
                resolution=store.load(project).settings.resolution,
                frame_rate=store.load(project).settings.frame_rate,
            )
        record = next((item for item in saved.renders if item.id == key), None)
        path = store.exports_directory(project) / f"{key}.mp4"
        if (
            record
            and record.status == "succeeded"
            and path.is_file()
            and not path.is_symlink()
            and (
                record.output_key is None or output_identity(path) == record.output_key
            )
            and (record.report or not action.inspect)
        ):
            return
        if record is None:
            snapshot = store.export_snapshot(project, revision)
            settings = output_settings(snapshot, expected)
            primary = (
                snapshot.timeline.tracks[0].clips if snapshot.timeline.tracks else ()
            )
            shot_lengths = [
                clip.source_end_us - clip.source_start_us for clip in primary
            ]
            shot_lengths.extend(scene.duration_us for scene in snapshot.timeline.scenes)
            record = Render(
                authored_average_shot_us=round(mean(shot_lengths))
                if shot_lengths
                else None,
                id=key,
                input_key=render_input_key(
                    store,
                    snapshot.model_copy(update={"settings": settings}),
                    self.ffmpeg,
                ),
                project_id=project,
                revision=revision,
                preview=action.kind == "preview",
                mode=action.mode,
                expected=expected.model_copy(
                    update={"resolution": settings.resolution}
                ),
                expected_duration_us=timeline_end(snapshot.timeline),
                findings=timeline_findings(snapshot, saved.brief),
            )
            with self.lock:
                self._render(
                    store, self.load(store, saved.project_id, saved.id), record
                )
        if not receipt.render_id:
            checkpoint(render_id=key, detail="Rendering video")
        try:
            if record.preview and not path.exists():
                cached = next(
                    (
                        item
                        for item in reversed(saved.renders)
                        if item.id != key
                        and item.preview
                        and item.status == "succeeded"
                        and item.project_id == project
                        and item.revision == revision
                        and item.mode == record.mode
                        and item.expected == record.expected
                        and record.input_key is not None
                        and item.input_key == record.input_key
                        and item.output_key is not None
                    ),
                    None,
                )
                if cached:
                    try:
                        link(self.output(store, cached), path)
                        record = record.model_copy(update={"cached": True})
                    except (OSError, ExportNotFound):
                        pass
            if path.is_symlink() or not path.is_file():
                try:
                    job = exports.get(project, key)
                except ExportNotFound:
                    job = None
                if job is None or job.status not in ACTIVE:
                    settings = output_settings(
                        store.export_snapshot(project, revision), expected
                    )
                    exports.start(
                        store,
                        project,
                        revision,
                        preview=record.preview,
                        mode=record.mode,
                        job_id=key,
                        settings_override=settings,
                    )
                job = self._poll(
                    event,
                    lambda: exports.get(project, key),
                    lambda: exports.cancel(project, key),
                    lambda item: item.status in ACTIVE,
                    observe=lambda item: (
                        item.stage or "Rendering",
                        item.progress * 9 // 10,
                    ),
                    checkpoint=checkpoint,
                )
                if job.status != "succeeded":
                    raise InvalidEdit(job.error or "The video could not be rendered.")
            identity = output_identity(path)
            if identity is None or (
                record.output_key and record.output_key != identity
            ):
                raise InvalidEdit(
                    "The saved render was modified. Render this revision again in a new plan."
                )
            record = record.model_copy(
                update={"status": "succeeded", "error": None, "output_key": identity}
            )
            if action.inspect:
                checkpoint(
                    detail="Inspecting rendered streams and samples", progress=95
                )
                record = self._inspect(store, saved, record, event)
        except Exception as exc:
            record = record.model_copy(
                update={
                    "status": "succeeded"
                    if path.is_file() and not path.is_symlink()
                    else "cancelled"
                    if event.is_set()
                    else "failed",
                    "error": str(exc)[:500],
                }
            )
            raise
        finally:
            with self.lock:
                self._render(
                    store, self.load(store, saved.project_id, saved.id), record
                )

    def _frames(self, store, project, session, render, *, create=False):
        return self._owned(
            store.director_directory(project) / "frames" / str(session) / str(render),
            create=create,
        )

    def _inspect(self, store, saved, record, cancelled):
        path = self.output(store, record)
        frames = self._frames(store, saved.project_id, saved.id, record.id, create=True)
        with heavy_work:
            self._check_cancel(cancelled)
            control = RenderControl(record.mode, cancelled)
            context = render_control.set(control)
            try:
                report = inspect_render(
                    path, record, frames, control, self.ffmpeg, self.ffprobe
                )
                return record.model_copy(update={"report": report, "error": None})
            finally:
                render_control.reset(context)

    @staticmethod
    def output(store, record):
        path = store.exports_directory(record.project_id) / f"{record.id}.mp4"
        if (
            record.status != "succeeded"
            or output_identity(path) is None
            or (
                record.output_key is not None
                and output_identity(path) != record.output_key
            )
        ):
            raise ExportNotFound("The rendered video is unavailable.")
        return path

    @staticmethod
    def render_record(saved, render):
        record = next((item for item in saved.renders if item.id == render), None)
        if record is None:
            raise ExportNotFound("Director render not found.")
        return record

    def inspect(self, store, project, session, render):
        with self.lock:
            saved = self.load(store, project, session)
            record = self.render_record(saved, render)
            if record.report:
                return record.report
            self.output(store, record)
            if self.worker:
                raise EditConflict(
                    "Wait for the active Director plan to finish before on-demand inspection."
                )
        updated = self._inspect(store, saved, record, Event())
        with self.lock:
            self._render(store, self.load(store, project, session), updated)
        return updated.report

    def compare(self, store, project, session, render):
        saved = self.load(store, project, session)
        record = self.render_record(saved, render)
        if not record.report:
            raise InvalidEdit(
                "Inspect the rendered video before comparing its characteristics."
            )
        profiles = []
        for version in saved.versions:
            for stage in version.plan.stages:
                if isinstance(stage.action, EditAction):
                    profiles.extend(
                        op.profile
                        for op in stage.action.operations
                        if isinstance(op, Style)
                    )
            if any(receipt.render_id == render for receipt in version.receipts):
                break
        profile = next(
            (
                item
                for item in reversed(profiles)
                if item.reference_id and item.reference_project_id
            ),
            None,
        )
        if profile is None:
            raise InvalidEdit(
                "This render has no applied profile linked to a measured reference."
            )
        saved_profile = self.profile(store, profile.id)
        if (saved_profile.reference_id, saved_profile.reference_project_id) != (
            profile.reference_id,
            profile.reference_project_id,
        ):
            raise InvalidEdit("Select a saved reference-derived style for comparison.")
        reference = self.reference(
            store, profile.reference_project_id, profile.reference_id
        )
        metrics = reference.metrics
        if metrics is None:
            raise InvalidEdit("The source reference measurement is unavailable.")
        return StyleComparison(
            render_id=render,
            reference_id=reference.id,
            reference_average_shot_us=metrics.average_shot_us,
            authored_average_shot_us=record.authored_average_shot_us,
            reference_audio_rms_dbfs=metrics.audio_rms_dbfs,
            render_audio_rms_dbfs=record.report.audio_rms_dbfs,
            reference_colours=metrics.colours,
            render_colours=record.report.colours,
            compatibility=compatibility(profile),
        )

    def frame(self, store, project, session, record, index):
        if not record.report or index not in {
            point.index for point in record.report.frames_available
        }:
            raise ExportNotFound("Preview frame not found.")
        path = self._frames(store, project, session, record.id) / f"{index}.jpg"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 128 * 1024:
            raise ExportNotFound("Preview frame is unavailable.")
        return path

    def share(self, store, project, session, render, indices, token=None):
        with self.lock:
            record = self.render_record(self.load(store, project, session), render)
            items = tuple(
                self.frame(store, project, session, record, index) for index in indices
            )
            binding = ("frames", project, session, render, tuple(indices))
            if token is None:
                return self.mint(binding)
            self._consume(token, binding)
            return tuple(path.read_bytes() for path in items)

    def _shorts(self, store, saved, receipt, action, key, exports, event, checkpoint):
        project = saved.project_id
        repo = Repository(store, project)
        identifier = uuid5(key, "analysis")
        request = action.analysis.model_copy(update={"request_id": identifier})
        if not receipt.shorts:
            checkpoint(analysis_id=identifier, detail="Analyzing podcast locally")
            status = self.analyses.start(store, project, request)
            if status.status in {"interrupted", "failed", "cancelled"}:
                self.analyses.start(store, project, request, resume=identifier)
            status = self._poll(
                event,
                lambda: self.analyses.status(repo, identifier),
                lambda: self.analyses.cancel(repo, identifier),
                lambda item: item.status in ACTIVE,
                observe=lambda item: (
                    item.stage or "Analyzing recording",
                    item.progress * 6 // 10,
                ),
                checkpoint=checkpoint,
            )
            if status.status != "succeeded":
                raise InvalidEdit(status.error or "The recording analysis failed.")
        if receipt.candidate_revision is None:
            checkpoint(detail="Ranking podcast highlights", progress=65)
            candidates = self.clipping.list_candidates(
                project, identifier, store, offset=0, limit=40
            )
            if not candidates.items:
                request = action.candidates.model_copy(
                    update={"revision": candidates.revision, "limit": 40}
                )
                self.clipping.generate(project, identifier, request, store)
                candidates = self.clipping.list_candidates(
                    project, identifier, store, offset=0, limit=40
                )
            options = [
                item
                for item in candidates.items
                if not any(
                    moment.asset_id == item.asset_id
                    and moment.start_us < item.end_us
                    and item.start_us < moment.end_us
                    for moment in saved.brief.excluded
                )
            ]
            selected = []
            for moment in saved.brief.required:
                matching = next(
                    (
                        item
                        for item in (*selected, *options)
                        if item.asset_id == moment.asset_id
                        and item.start_us <= moment.start_us
                        and moment.end_us <= item.end_us
                    ),
                    None,
                )
                if matching is None:
                    raise InvalidEdit(
                        "No ranked highlight includes a required moment. Use an explicit clip boundary."
                    )
                if matching not in selected:
                    selected.append(matching)
            if len(selected) > action.candidates.limit:
                raise InvalidEdit(
                    "Increase the requested short count to include all required highlights."
                )
            selected.extend(item for item in options if item not in selected)
            selected = selected[: action.candidates.limit]
            if not selected:
                raise InvalidEdit("No highlights met the brief constraints.")
            updated = checkpoint(
                candidates=tuple(item.id for item in selected),
                candidate_revision=candidates.revision,
            )
            receipt = next(
                item
                for item in updated.current.receipts
                if item.stage_id == receipt.stage_id
            )
        if len(receipt.shorts) < len(receipt.candidates):
            self._check_cancel(event)
            production = self.clipping.generate_shorts(
                project,
                identifier,
                Produce(
                    revision=receipt.candidate_revision,
                    candidate_ids=receipt.candidates,
                    output=action.output,
                    style=action.style,
                    brand=saved.brief.brand,
                ),
                store,
            )
            shorts = tuple(item.short for item in production.items if item.short)
            checkpoint(
                shorts=shorts, detail="Created editable short projects", progress=80
            )
            errors = [item.error for item in production.items if item.error]
            if errors:
                raise InvalidEdit(
                    "Some shorts could not be created: " + "; ".join(errors)
                )
        else:
            shorts = receipt.shorts
        if action.export_batch:
            self._check_cancel(event)
            batch_id = uuid5(key, "batch")
            batch_request = BatchRequest(
                items=tuple(
                    ExportItem(project_id=item.project_id, revision=item.revision)
                    for item in shorts
                ),
                mode=action.analysis.mode,
                request_id=batch_id,
            )
            checkpoint(batch_id=batch_id, detail="Exporting short projects")
            batch = self.batches.start(store, repo, exports, batch_request)
            if any(
                item.status in {"interrupted", "cancelled", "failed"}
                for item in batch.items
            ):
                self.batches.retry(store, repo, exports, batch_id, None)
            batch = self._poll(
                event,
                lambda: self.batches.get(store, repo, batch_id),
                lambda: self.batches.cancel(repo, exports, batch_id, None),
                lambda item: any(child.status in ACTIVE for child in item.items),
                observe=lambda item: (
                    "Exporting short projects",
                    80 + round(mean(child.progress for child in item.items) / 5),
                ),
                checkpoint=checkpoint,
            )
            if any(item.status != "succeeded" for item in batch.items):
                raise InvalidEdit(
                    "Some short exports need attention. Review the saved batch status and retry."
                )

    def _ref_path(self, store, project, identifier, *, create=False):
        return (
            self._owned(store.director_directory(project) / "references", create=create)
            / f"{identifier}.json"
        )

    def reference(self, store, project, identifier):
        with self.lock:
            result = read_document(
                Reference,
                self._ref_path(store, project, identifier),
                "Reference analysis not found.",
            )
            if result.status in ACTIVE and not (
                self.reference_worker and self.reference_worker[0] == identifier
            ):
                return result.model_copy(
                    update={
                        "status": "interrupted",
                        "stage": "Retry analysis to resume.",
                    }
                )
            return result

    def ref_ids(self, store, project):
        root = self._ref_path(store, project, uuid4()).parent
        return tuple(
            UUID(path.stem)
            for path in sorted(root.glob("*.json"))[:20]
            if not path.is_symlink()
        )

    def analyze(self, store, project, request, *, cancelled=None):
        asset = next(
            (
                item
                for item in store.load(project).assets
                if item.id == request.asset_id
            ),
            None,
        )
        if (
            not asset
            or asset.kind != "video"
            or not asset.duration_us
            or request.start_us >= asset.duration_us
        ):
            raise InvalidEdit(
                "Choose an imported video and a sample start within that reference."
            )
        path = store.media_path(project, asset.id)
        transcript = (
            self.transcripts.load(store, project, request.transcript_id)
            if request.transcript_id
            else None
        )
        if transcript and transcript.asset_id != asset.id:
            raise InvalidEdit("The transcript must belong to the reference recording.")
        metadata = path.stat()
        data = f"reelio-reference-v1:{project}:{metadata.st_size}:{metadata.st_mtime_ns}:{request.model_dump_json()}"
        if transcript:
            data += hashlib.sha256(transcript.model_dump_json().encode()).hexdigest()
        identifier = uuid5(NAMESPACE_URL, data)
        with self.lock:
            target = self._ref_path(store, project, identifier, create=True)
            if target.is_file():
                found = self.reference(store, project, identifier)
                if found.status in {*ACTIVE, "succeeded"}:
                    return found.model_copy(
                        update={"cached": found.status == "succeeded"}
                    )
            elif sum(1 for _ in target.parent.glob("*.json")) >= 100:
                raise InvalidEdit(
                    "The project has reached its reference analysis limit."
                )
            if self.reference_worker or not heavy_work.acquire(blocking=False):
                raise EditConflict(
                    "Reelio is processing media. Retry after the active job finishes."
                )
            status = Reference(id=identifier, request=request, notes=REFERENCE_NOTES)
            cancelled = cancelled if cancelled is not None else Event()
            worker = Thread(
                target=self._reference_work,
                args=(target, status, asset, path, transcript, cancelled),
                daemon=True,
            )
            self.reference_worker = (identifier, cancelled, worker)
            try:
                write_document(status, target)
                worker.start()
            except Exception:
                self.reference_worker = None
                heavy_work.release()
                raise
            return status

    def _reference_work(self, target, status, asset, path, transcript, cancelled):
        started = monotonic()
        control = RenderControl(status.request.mode, cancelled)
        context = render_control.set(control)

        def progress(stage):
            with self.lock:
                write_document(
                    status.model_copy(update={"status": "running", "stage": stage}),
                    target,
                )

        try:
            metrics = analyze_reference(
                asset, path, status.request, transcript, control, self.ffmpeg, progress
            )
            self._check_cancel(cancelled)
            update = {"status": "succeeded", "stage": "Measured", "metrics": metrics}
        except Exception as error:
            update = {
                "status": "cancelled" if cancelled.is_set() else "failed",
                "stage": "Analysis stopped",
                "error": str(error)[:500],
            }
        finally:
            render_control.reset(context)
        with self.lock:
            try:
                write_document(
                    status.model_copy(
                        update={**update, "wall_s": round(monotonic() - started, 3)}
                    ),
                    target,
                )
            finally:
                self.reference_worker = None
                heavy_work.release()

    def _profiles(self, store, *, create=False):
        return self._owned(store.root / ".director-profiles", create=create)

    def profile(self, store, identifier):
        return read_document(
            Profile,
            self._profiles(store) / f"{identifier}.json",
            "Style profile not found.",
        )

    def profiles(self, store, offset, limit):
        paths = sorted(self._profiles(store).glob("*.json"))
        return tuple(
            self.profile(store, UUID(item.stem))
            for item in paths[offset : offset + limit]
            if not item.is_symlink()
        )

    def save_profile(
        self,
        store,
        profile=None,
        *,
        source=None,
        name=None,
        imported=False,
        duplicate=None,
    ):
        with self.lock:
            if duplicate:
                profile = self.profile(store, duplicate)
                profile = profile.model_copy(
                    update={"id": uuid4(), "name": f"{profile.name[:115]} copy"}
                )
            elif source:
                project, reference = source
                profile = reference_profile(
                    project, self.reference(store, project, reference), name
                )
            else:
                profile = profile.model_copy(
                    update={
                        "id": uuid4(),
                        "revision": 1,
                        "reference_id": None,
                        "reference_project_id": None,
                        "provenance": "imported" if imported else "manual",
                    }
                )
            root = self._profiles(store, create=True)
            if sum(1 for _ in root.glob("*.json")) >= 200:
                raise InvalidEdit(
                    "The local style library has reached its 200 profile limit."
                )
            profile = profile.model_copy(update={"revision": 1})
            write_document(profile, root / f"{profile.id}.json")
            return profile

    def edit_profile(self, store, identifier, profile, revision):
        with self.lock:
            current = self.profile(store, identifier)
            if current.revision != revision:
                raise EditConflict(
                    "The style profile changed. Reload it before editing."
                )
            stored = profile.model_copy(
                update={
                    "id": identifier,
                    "revision": revision + 1,
                    "provenance": current.provenance,
                    "reference_id": current.reference_id,
                    "reference_project_id": current.reference_project_id,
                }
            )
            write_document(stored, self._profiles(store) / f"{identifier}.json")
            return stored

    def shutdown(self):
        with self.lock:
            workers = tuple(
                worker for worker in (self.worker, self.reference_worker) if worker
            )
            for _, cancelled, _ in workers:
                cancelled.set()
        for _, _, worker in workers:
            worker.join(timeout=10)

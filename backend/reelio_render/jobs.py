import hashlib
import logging
import subprocess
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict

from reelio_core.camera import apply_layout
from reelio_core.camera_models import Aspect, Canvas, OutputLayout
from reelio_core.canvas import canvas_size
from reelio_core.errors import EditConflict, ExportNotFound, InvalidEdit, ProjectError
from reelio_core.models import (
    Clip,
    Project,
    ProjectSettings,
    Resolution,
    Timeline,
    Track,
)
from reelio_core.resources import heavy_work, log_job_result
from reelio_core.store import ProjectStore, media_fingerprint

from .control import PROFILES, Mode, RenderCancelled, RenderControl, render_control
from .errors import HardwareEncodingFailed, RenderFailed
from .ffmpeg import RenderPlan, build_plan, render_mp4, with_source_rate

logger = logging.getLogger(__name__)


def proposal_key(timeline, layout):
    value = timeline.model_dump_json()
    if layout:
        value += layout[0] + layout[1].model_dump_json()
    return hashlib.sha256(value.encode()).hexdigest()


def render_input_key(
    store: ProjectStore, project: Project, executable: str, source: UUID | None = None
) -> str:
    digest = hashlib.sha256(
        f"reelio:render:v2:{executable}:{project.settings.model_dump_json()}".encode()
    )
    for asset in project.assets:
        if source is not None and asset.id != source:
            continue
        try:
            identity = media_fingerprint(store.media_path(project.id, asset.id))
        except (OSError, ProjectError):
            identity = None
        digest.update(f"{asset.id}:{identity}".encode())
    return digest.hexdigest()


def output_identity(path: Path) -> tuple[int, ...] | None:
    try:
        if not path.is_symlink() and path.is_file():
            identity = media_fingerprint(path)
            return identity if identity[2] > 0 else None
    except OSError:
        pass
    return None


class ExportStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    project_id: UUID
    revision: int
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"] = "queued"
    error: str | None = None
    stage: str | None = None
    progress: int = 0
    preview: bool = False
    audio_preview: bool = False
    proposal: str | None = None
    visual_baseline: bool = False
    mode: Mode = "eco"
    source_asset_id: UUID | None = None
    scene_id: UUID | None = None


class ExportJobs:
    def __init__(self, ffmpeg: str = "ffmpeg"):
        self.ffmpeg = ffmpeg
        self._jobs: dict[UUID, ExportStatus] = {}
        self._retained: set[UUID] = set()
        self._input_keys: dict[UUID, str] = {}
        self._output_keys: dict[UUID, tuple[int, ...]] = {}
        self._active: UUID | None = None
        self._lock = Lock()
        self._cancel: Event | None = None
        self._worker: Thread | None = None
        self._nvenc: bool | None = None

    def start(
        self,
        store: ProjectStore,
        project_id: UUID,
        revision: int,
        *,
        preview: bool = False,
        regenerate: bool = False,
        audio_preview: bool = False,
        visual_baseline: bool = False,
        mode: Mode = "eco",
        source_asset_id: UUID | None = None,
        scene_id: UUID | None = None,
        settings_override: ProjectSettings | None = None,
        original_frame: bool = False,
        minimum_us: int = 0,
        layout: tuple[Aspect, OutputLayout] | None = None,
        job_id: UUID | None = None,
        preview_timeline: Timeline | None = None,
        canvas_override: Canvas | None = None,
    ) -> ExportStatus:
        snapshot = store.export_snapshot(project_id, revision)
        proposal = None
        if preview_timeline is not None:
            if not preview:
                raise InvalidEdit("A proposal must be previewed before applying.")
            proposal = proposal_key(preview_timeline, layout)
            snapshot = snapshot.model_copy(update={"timeline": preview_timeline})
        if layout:
            if layout[0] == "16:9" and snapshot.timeline.canvas:
                canvas_override = Canvas(
                    aspect="16:9", edge=snapshot.timeline.canvas.edge or 720
                )
            snapshot = apply_layout(snapshot, *layout)
        if settings_override is not None:
            snapshot = snapshot.model_copy(update={"settings": settings_override})
        if canvas_override:
            timeline = snapshot.timeline.model_copy(update={"canvas": canvas_override})
            if canvas_override.framing.mode == "smart":
                from reelio_clipping.analysis import track_canvas

                timeline = track_canvas(snapshot, timeline, store, self.ffmpeg)
            snapshot = snapshot.model_copy(update={"timeline": timeline})
        size = (
            canvas_size(snapshot)
            if not (layout or original_frame or audio_preview)
            or snapshot.timeline.canvas
            else snapshot.settings.resolution
        )
        if layout and not snapshot.timeline.canvas:
            from reelio_core.camera import output_resolution

            size = output_resolution(snapshot.settings.resolution, layout[0])
        preview_resolution = None
        if visual_baseline:
            snapshot = snapshot.model_copy(
                update={
                    "timeline": snapshot.timeline.model_copy(update={"visual": None})
                }
            )

        if source_asset_id is not None:
            source = next(
                (asset for asset in snapshot.assets if asset.id == source_asset_id),
                None,
            )
            if source is None or source.kind != "video" or source.duration_us is None:
                raise InvalidEdit(
                    "A source proxy requires a video with a known duration."
                )
            if snapshot.timeline.background:
                snapshot = with_source_rate(snapshot, [source])
            size = source.resolution or size
            clip = Clip(
                asset_id=source.id,
                source_start_us=0,
                source_end_us=source.duration_us,
                timeline_start_us=0,
            )
            snapshot = snapshot.model_copy(
                update={
                    "timeline": Timeline(
                        tracks=(Track(name="Source proxy", clips=(clip,)),)
                    ),
                }
            )
        if scene_id is not None:
            scene = next(
                (item for item in snapshot.timeline.scenes if item.id == scene_id), None
            )
            if scene is None:
                raise InvalidEdit("The selected scene does not exist.")
            timeline = Timeline(
                scenes=(scene.model_copy(update={"start_us": 0}),),
                brand=snapshot.timeline.brand,
                canvas=snapshot.timeline.canvas,
                output_aspect_ratio=snapshot.timeline.output_aspect_ratio,
            )
            snapshot = snapshot.model_copy(update={"timeline": timeline})
        if audio_preview:
            preview = True
            timeline = snapshot.timeline.model_copy(
                update={
                    "motion": (),
                    "text": (),
                    "transitions": (),
                    "camera": (),
                    "visual": None,
                    "output_aspect_ratio": None,
                }
            )
            settings = snapshot.settings.model_copy(
                update={"resolution": Resolution(width=160, height=90)}
            )
            snapshot = snapshot.model_copy(
                update={"timeline": timeline, "settings": settings}
            )
            size = settings.resolution
        if preview:
            profile = PROFILES[mode]
            max_width, max_height = profile.preview_width, profile.preview_height
            if size.height > size.width:
                max_width, max_height = max_height, max_width
            scale = min(1, max_width / size.width, max_height / size.height)
            preview_resolution = Resolution(
                width=max(2, int(size.width * scale) // 2 * 2),
                height=max(2, int(size.height * scale) // 2 * 2),
            )
        plan = build_plan(
            snapshot,
            resolution=preview_resolution,
            audio_only=audio_preview,
            original_frame=original_frame,
            layout=layout[1] if layout else None,
            minimum_us=minimum_us,
        )
        input_key = (
            render_input_key(store, snapshot, self.ffmpeg, source_asset_id)
            if preview and job_id is None
            else None
        )
        if input_key and proposal:
            input_key += ":proposal=" + proposal
        if input_key and minimum_us:
            input_key += f":minimum={minimum_us}"
        if input_key and layout:
            input_key += f":{layout[0]}:{layout[1].model_dump_json()}"
        with self._lock:
            if input_key is not None and settings_override is None and not regenerate:
                for cached in reversed(self._jobs.values()):
                    if (
                        cached.project_id == project_id
                        and cached.preview
                        and cached.audio_preview == audio_preview
                        and cached.visual_baseline == visual_baseline
                        and cached.mode == mode
                        and cached.status == "succeeded"
                        and cached.source_asset_id == source_asset_id
                        and cached.scene_id == scene_id
                        and self._input_keys.get(cached.id) == input_key
                        and (source_asset_id is not None or cached.revision == revision)
                    ):
                        file = store.exports_directory(project_id) / f"{cached.id}.mp4"
                        identity = output_identity(file)
                        if identity and identity == self._output_keys.get(cached.id):
                            return cached
            if self._active is not None:
                raise EditConflict(
                    "An export is already running. Try again when it finishes."
                )
            if not heavy_work.acquire(blocking=False):
                raise EditConflict(
                    "Reelio is processing media. Try again when the current job finishes."
                )
            job = ExportStatus(
                id=job_id or uuid4(),
                project_id=project_id,
                revision=revision,
                preview=preview,
                proposal=proposal,
                audio_preview=audio_preview,
                visual_baseline=visual_baseline,
                mode=mode,
                source_asset_id=source_asset_id,
                scene_id=scene_id,
            )
            self._jobs[job.id] = job
            if input_key is not None:
                self._input_keys[job.id] = input_key
            if job_id is not None:
                self._retained.add(job.id)
            self._active = job.id
            self._cancel = Event()
            if len(self._jobs) > 64:
                expired = self._jobs.pop(next(iter(self._jobs)))
                self._input_keys.pop(expired.id, None)
                self._output_keys.pop(expired.id, None)
                retained = expired.id in self._retained
                self._retained.discard(expired.id)
                if expired.preview and not retained:
                    try:
                        (
                            store.exports_directory(expired.project_id)
                            / f"{expired.id}.mp4"
                        ).unlink(missing_ok=True)
                    except (OSError, ProjectError):
                        logger.debug(
                            "Could not remove an expired preview", exc_info=True
                        )
            try:
                self._worker = Thread(
                    target=self._render,
                    args=(store, job, plan, self._cancel),
                    daemon=True,
                )
                self._worker.start()
            except RuntimeError as error:
                del self._jobs[job.id]
                self._retained.discard(job.id)
                self._input_keys.pop(job.id, None)
                self._active = None
                self._cancel = None
                self._worker = None
                heavy_work.release()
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
                if job.project_id == project_id and not job.preview:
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

    def shutdown(self) -> None:
        with self._lock:
            worker = self._worker
            if self._cancel:
                self._cancel.set()
        if worker:
            worker.join(timeout=10)

    def cancel(self, project_id: UUID, job_id: UUID) -> ExportStatus:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.project_id != project_id:
                raise ExportNotFound("Export not found.")
            if self._active == job_id and self._cancel:
                self._cancel.set()
                job = job.model_copy(update={"stage": "Cancelling export"})
                self._jobs[job_id] = job
            return job

    def _hardware_available(self) -> bool:
        if self._nvenc is None:
            try:
                trial = subprocess.run(
                    [
                        self.ffmpeg,
                        "-nostdin",
                        "-loglevel",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        "color=size=256x144:duration=0.05",
                        "-frames:v",
                        "1",
                        "-c:v",
                        "h264_nvenc",
                        "-f",
                        "null",
                        "-",
                    ],
                    capture_output=True,
                    timeout=6,
                    check=False,
                )
                self._nvenc = trial.returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                self._nvenc = False
        return self._nvenc

    def _render(
        self, store: ProjectStore, job: ExportStatus, plan: RenderPlan, cancel: Event
    ) -> None:
        with self._lock:
            self._jobs[job.id] = job.model_copy(
                update={"status": "running", "stage": "Preparing video and audio"}
            )
        started = monotonic()
        message = None
        status = "succeeded"
        control = RenderControl(job.mode, cancel)
        token = render_control.set(control)
        output = None
        try:
            directory = store.exports_directory(job.project_id)
            directory.mkdir(exist_ok=True)

            def resolve(asset_id: UUID) -> Path:
                return store.media_path(job.project_id, asset_id)

            def progress(stage: str, percent: int) -> None:
                with self._lock:
                    if cancel.is_set():
                        return
                    self._jobs[job.id] = self._jobs[job.id].model_copy(
                        update={"stage": stage, "progress": percent}
                    )

            output = directory / f"{job.id}.mp4"
            control.progress = progress
            control.check()
            control.hardware = (
                job.mode == "performance" or (plan.automated and not job.preview)
            ) and self._hardware_available()
            optional = (
                {"visual_dir": store.visual_directory(job.project_id)}
                if plan.visual
                else {}
            )
            try:
                if plan.motion is not None or plan.behind_motion is not None:
                    render_mp4(
                        plan,
                        resolve,
                        output,
                        self.ffmpeg,
                        progress=progress,
                        **optional,
                    )
                else:
                    render_mp4(plan, resolve, output, self.ffmpeg, **optional)
            except HardwareEncodingFailed:
                control.hardware = False
                self._nvenc = False
                progress("Retrying with software encoding", 0)
                render_mp4(
                    plan, resolve, output, self.ffmpeg, progress=progress, **optional
                )
        except RenderCancelled:
            status = "cancelled"
        except (RenderFailed, ProjectError) as error:
            status = "failed"
            message = str(error)
        except Exception:
            status = "failed"
            logger.exception("Export failed")
            message = "Reelio could not complete the export or save the output."
        finally:
            render_control.reset(token)
            with self._lock:
                if status == "succeeded" and output is not None and not cancel.is_set():
                    identity = output_identity(output)
                    if identity is not None:
                        self._output_keys[job.id] = identity
                if cancel.is_set():
                    status, message = "cancelled", None
                    if output is not None:
                        try:
                            output.unlink(missing_ok=True)
                        except OSError:
                            logger.exception("Could not clean cancelled export")
                self._jobs[job.id] = self._jobs[job.id].model_copy(
                    update={
                        "status": status,
                        "error": message,
                        "stage": None,
                        "progress": 100
                        if status == "succeeded"
                        else self._jobs[job.id].progress,
                    },
                )
                self._active = None
                self._cancel = None
                self._worker = None
                heavy_work.release()
            log_job_result("export", job.id, status, monotonic() - started)

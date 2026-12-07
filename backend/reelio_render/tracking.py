from collections.abc import Callable
from math import exp, hypot
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from reelio_core.camera_models import Region
from reelio_core.errors import EditConflict, InvalidEdit, ProjectError
from reelio_core.models import MediaAsset
from reelio_core.resources import heavy_work
from reelio_core.schema import Duration, Timestamp
from reelio_core.store import ProjectStore

from .control import Mode, RenderCancelled, RenderControl, render_control
from .errors import RenderFailed
from .ffmpeg import _run

MAX_SAMPLES = 480
MAX_SUBJECTS = 32


class TrackingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    asset_id: UUID
    start_us: Timestamp = 0
    end_us: Duration | None = None
    interval_us: Annotated[int, Field(strict=True, ge=100_000, le=2_000_000)] = 500_000
    mode: Mode = "eco"
    region: Region | None = None


class Observation(BaseModel):
    time_us: int
    box: Region
    confidence: float


class Subject(BaseModel):
    id: int
    samples: int
    first_seen_us: int
    last_seen_us: int
    confidence: float
    initial_box: Region


class TrackingStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    asset_id: UUID
    start_us: int
    end_us: int
    interval_us: int
    method: Literal["face", "region"]
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"] = "queued"
    stage: str = "Queued"
    progress: int = 0
    subjects: tuple[Subject, ...] = ()
    error: str | None = None


def _region(x: int, y: int, w: int, h: int, width: int, height: int) -> Region:
    return Region(x=x / width, y=y / height, width=w / width, height=h / height)


def _center(box: Region) -> tuple[float, float]:
    return box.x + box.width / 2, box.y + box.height / 2


def associate(
    histories: dict[int, list[Observation]],
    detections: list[Observation],
    interval_us: int,
) -> None:
    pairs = []
    for index, detection in enumerate(detections):
        x, y = _center(detection.box)
        for identifier, history in histories.items():
            prior = history[-1]
            px, py = _center(prior.box)
            distance = hypot(px - x, py - y)
            age = (detection.time_us - prior.time_us) / interval_us
            tolerance = min(0.25, 0.065 + 0.07 * age)
            if distance <= tolerance:
                pairs.append((distance, identifier, index))
    matched, used = set(), set()
    for _, identifier, index in sorted(pairs):
        if identifier not in matched and index not in used:
            histories[identifier].append(detections[index])
            matched.add(identifier)
            used.add(index)
    for index, detection in enumerate(detections):
        if index not in used and len(histories) < MAX_SUBJECTS:
            histories[len(histories) + 1] = [detection]


def analyze_subjects(
    asset: MediaAsset,
    path: Path,
    request: TrackingRequest,
    end: int,
    ffmpeg: str,
    control: RenderControl,
    progress: Callable[[str, int], None],
) -> dict[int, list[Observation]]:
    try:
        import cv2
        import numpy as np
    except ImportError as error:
        raise RenderFailed(
            "Install the optional camera extra for OpenCV tracking."
        ) from error

    cv2.setNumThreads(1)
    if not asset.resolution:
        raise RenderFailed("This video has no usable picture dimensions.")
    original = asset.resolution
    edge = {"eco": 384, "balanced": 480, "performance": 640}[request.mode]
    ratio = min(1, edge / max(original.width, original.height))
    width, height = (
        max(2, round(original.width * ratio)),
        max(2, round(original.height * ratio)),
    )
    sample_count = (
        end - request.start_us + request.interval_us - 1
    ) // request.interval_us
    deadline = monotonic() + 120
    with (
        TemporaryDirectory(prefix="reelio-camera-") as directory,
        path.open("rb") as source,
    ):
        work = Path(directory)
        raw = work / "sampled.gray"
        control.check(work)
        control.check_memory()
        progress("Sampling picture frames", 5)
        _run(
            ffmpeg,
            [
                "-threads",
                "1",
                "-filter_threads",
                "1",
                "-ss",
                f"{request.start_us / 1e6:.6f}",
                "-protocol_whitelist",
                "fd",
                "-format_whitelist",
                "mov,matroska,ogg",
                "-i",
                "fd:",
                "-map",
                "0:V:0",
                "-an",
                "-vf",
                f"fps=1000000/{request.interval_us}:start_time=0,scale={width}:{height}:flags=area,format=gray",
                "-frames:v",
                str(sample_count),
                "-threads",
                "1",
                "-f",
                "rawvideo",
                str(raw),
            ],
            deadline,
            source,
            watch=work,
        )
        detector = None
        if request.region is None:
            detector = cv2.CascadeClassifier(
                cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
            )
            if detector.empty():
                raise RenderFailed("The OpenCV face classifier is unavailable.")
        histories: dict[int, list[Observation]] = {}
        template = None
        previous = None
        with raw.open("rb") as frames:
            for index in range(sample_count):
                control.check()
                if monotonic() >= deadline:
                    raise RenderFailed(
                        "Subject analysis timed out. Try a shorter range."
                    )
                packed = frames.read(width * height)
                if len(packed) != width * height:
                    break
                gray = np.frombuffer(packed, dtype=np.uint8).reshape(height, width)
                timestamp = request.start_us + index * request.interval_us
                if detector is not None:
                    boxes, _, weights = detector.detectMultiScale3(
                        cv2.equalizeHist(gray),
                        scaleFactor=1.12,
                        minNeighbors=4,
                        minSize=(22, 22),
                        outputRejectLevels=True,
                    )
                    detections = [
                        Observation(
                            time_us=timestamp,
                            box=_region(x, y, w, h, width, height),
                            confidence=round(1 / (1 + exp(-float(weight) / 3)), 3),
                        )
                        for (x, y, w, h), weight in zip(boxes, weights, strict=True)
                        if w >= width * 0.05 and h >= height * 0.05
                    ]
                    detections.sort(
                        key=lambda item: item.box.width * item.box.height, reverse=True
                    )
                    associate(histories, detections[:8], request.interval_us)
                elif request.region:
                    region = request.region
                    if template is None:
                        x, y = int(region.x * width), int(region.y * height)
                        w = max(4, int(region.width * width))
                        h = max(4, int(region.height * height))
                        template = gray[
                            y : min(height, y + h), x : min(width, x + w)
                        ].copy()
                        if min(template.shape) < 4 or float(template.std()) < 3:
                            raise RenderFailed(
                                "Choose a subject region with visible detail."
                            )
                        previous = (x, y)
                    h, w = template.shape
                    x, y = previous
                    radius_x, radius_y = (
                        max(w // 2, width // 6),
                        max(h // 2, height // 6),
                    )
                    sx, sy = max(0, x - radius_x), max(0, y - radius_y)
                    search = gray[
                        sy : min(height, y + h + radius_y),
                        sx : min(width, x + w + radius_x),
                    ]
                    scores = cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED)
                    _, confidence, _, (dx, dy) = cv2.minMaxLoc(scores)
                    if confidence >= 0.35:
                        previous = (sx + dx, sy + dy)
                        histories.setdefault(1, []).append(
                            Observation(
                                time_us=timestamp,
                                box=_region(*previous, w, h, width, height),
                                confidence=round(confidence, 3),
                            )
                        )
                if index % 4 == 0:
                    progress(
                        "Tracking subjects", 35 + round(64 * (index + 1) / sample_count)
                    )
        return histories


class TrackingJobs:
    def __init__(self, ffmpeg: str = "ffmpeg"):
        self.ffmpeg = ffmpeg
        self._jobs = {}
        self._keys = {}
        self._samples = {}
        self._lock = Lock()
        self._active = None
        self._worker = None

    def start(
        self, store: ProjectStore, project_id: UUID, request: TrackingRequest
    ) -> TrackingStatus:
        asset = next(
            (
                item
                for item in store.load(project_id).assets
                if item.id == request.asset_id
            ),
            None,
        )
        if not asset or asset.kind != "video" or not asset.duration_us:
            raise InvalidEdit("Select imported video with a known duration.")
        end = request.end_us or asset.duration_us
        if not request.start_us < end <= asset.duration_us:
            raise InvalidEdit("The tracking range must fall inside the source video.")
        if (end - request.start_us) > request.interval_us * MAX_SAMPLES:
            raise InvalidEdit(
                "Tracking allows at most 480 samples. Shorten the range or increase the interval."
            )
        path = store.media_path(project_id, asset.id)
        stat = path.stat()
        key = (
            project_id,
            asset.id,
            stat.st_mtime_ns,
            stat.st_size,
            end,
            request.model_dump_json(),
        )
        with self._lock:
            if identifier := self._keys.get(key):
                return self._jobs[identifier][1]
            if not heavy_work.acquire(blocking=False):
                raise EditConflict(
                    "Reelio is processing media. Try again when the active job finishes."
                )
            while len(self._jobs) >= 16:
                expired = next(iter(self._jobs))
                del self._jobs[expired]
                self._samples.pop(expired, None)
                self._keys = {
                    item: value
                    for item, value in self._keys.items()
                    if value != expired
                }
            job = TrackingStatus(
                id=uuid4(),
                asset_id=asset.id,
                start_us=request.start_us,
                end_us=end,
                interval_us=request.interval_us,
                method="region" if request.region else "face",
            )
            control = RenderControl(request.mode, Event())
            self._jobs[job.id] = (project_id, job)
            self._active = (job.id, control.cancelled)
            self._worker = Thread(
                target=self._work,
                args=(project_id, job, asset, path, request, key, control),
                daemon=True,
            )
            try:
                self._worker.start()
            except RuntimeError as error:
                self._jobs.pop(job.id)
                self._active = self._worker = None
                heavy_work.release()
                raise InvalidEdit("The tracking worker could not start.") from error
            return job

    def _work(self, project_id, job, asset, path, request, key, control):
        token = render_control.set(control)

        def progress(stage, percent):
            with self._lock:
                self._jobs[job.id] = (
                    project_id,
                    job.model_copy(
                        update={
                            "status": "running",
                            "stage": stage,
                            "progress": percent,
                        }
                    ),
                )

        result = None
        try:
            result = analyze_subjects(
                asset, path, request, job.end_us, self.ffmpeg, control, progress
            )
            summaries = tuple(
                Subject(
                    id=identifier,
                    samples=len(items),
                    first_seen_us=items[0].time_us,
                    last_seen_us=items[-1].time_us,
                    initial_box=items[0].box,
                    confidence=round(
                        sum(item.confidence for item in items) / len(items), 3
                    ),
                )
                for identifier, items in result.items()
            )
            update = {
                "status": "succeeded",
                "subjects": summaries,
                "stage": "Ready",
                "progress": 100,
            }
        except RenderCancelled:
            update = {"status": "cancelled", "stage": "Cancelled"}
        except (OSError, RenderFailed, ProjectError) as error:
            update = {
                "status": "failed",
                "stage": "Unable to track",
                "error": str(error),
            }
        except Exception:
            import logging

            logging.getLogger(__name__).exception("Subject analysis failed")
            update = {
                "status": "failed",
                "stage": "Unable to track",
                "error": "OpenCV could not analyze this source.",
            }
        finally:
            render_control.reset(token)
            with self._lock:
                if control.cancelled.is_set():
                    update = {"status": "cancelled", "stage": "Cancelled"}
                elif update["status"] == "succeeded":
                    self._samples[job.id] = result
                    self._keys[key] = job.id
                self._jobs[job.id] = (project_id, job.model_copy(update=update))
                self._active = self._worker = None
                heavy_work.release()

    def get(self, project_id: UUID, identifier: UUID) -> TrackingStatus:
        with self._lock:
            saved = self._jobs.get(identifier)
            if saved is None or saved[0] != project_id:
                raise InvalidEdit("Tracking job not found in this project.")
            return saved[1]

    def cancel(self, project_id: UUID, identifier: UUID) -> TrackingStatus:
        job = self.get(project_id, identifier)
        with self._lock:
            if self._active and self._active[0] == identifier:
                self._active[1].set()
        return job

    def observations(
        self, project_id: UUID, identifier: UUID, subject: int
    ) -> tuple[TrackingStatus, tuple[Observation, ...]]:
        with self._lock:
            saved = self._jobs.get(identifier)
            if (
                saved is None
                or saved[0] != project_id
                or saved[1].status != "succeeded"
            ):
                raise InvalidEdit(
                    "Complete subject analysis before using tracking samples."
                )
            items = self._samples[identifier].get(subject)
            if items is None:
                raise InvalidEdit("Choose a detected subject.")
            return saved[1], tuple(items)

    def shutdown(self):
        with self._lock:
            worker = self._worker
            if self._active:
                self._active[1].set()
        if worker:
            worker.join(timeout=10)


def tracking_effect(
    clip,
    asset: MediaAsset,
    resolution,
    job: TrackingStatus,
    observations: tuple[Observation, ...],
    settings,
    *,
    zoom: float,
    safe_margin: float,
):
    from reelio_core.camera import bound
    from reelio_core.camera_models import CameraEffect, CameraKeyframe, Transform

    width, height = asset.resolution.width, asset.resolution.height
    aspect = resolution.width / resolution.height
    crop_w = min(1, height * aspect / width)
    crop_h = min(1, width / aspect / height)
    min_us, max_us = clip.source_start_us, clip.source_end_us
    accepted = [
        item
        for item in observations
        if min_us <= item.time_us < max_us and item.confidence >= settings.confidence
    ]
    if not accepted:
        return CameraEffect(
            clip_id=clip.id,
            start_us=min_us,
            end_us=max_us,
            tracking=settings,
            framing="face" if job.method == "face" else "subject",
            safe_margin=safe_margin,
        )
    visible = 1 - 2 * safe_margin
    safe_zoom = min(
        [zoom]
        + [
            min(crop_w * visible / item.box.width, crop_h * visible / item.box.height)
            for item in accepted
        ]
    )
    safe_zoom = max(1.0, safe_zoom)
    points = []
    previous_time = min_us
    x, y = (0.5, 0.5)
    if accepted[0].time_us - min_us <= job.interval_us:
        x, y = _center(accepted[0].box)
    points.append(
        CameraKeyframe(offset_us=0, x=x, y=y, zoom=safe_zoom, easing="linear")
    )
    for item in accepted:
        if item.time_us == min_us:
            continue
        if item.time_us - previous_time > job.interval_us * 2:
            hold = item.time_us - job.interval_us
            points.append(
                CameraKeyframe(
                    offset_us=hold - min_us, x=x, y=y, zoom=safe_zoom, easing="linear"
                )
            )
            previous_time = hold
        target_x, target_y = _center(item.box)
        alpha = max(0.10, 1 - settings.smoothing)
        cap = min(0.16, 0.35 * (item.time_us - previous_time) / 1e6)
        x = bound(x + bound((target_x - x) * alpha, -cap, cap))
        y = bound(y + bound((target_y - y) * alpha, -cap, cap))
        points.append(
            CameraKeyframe(
                offset_us=item.time_us - min_us,
                x=x,
                y=y,
                zoom=safe_zoom,
                easing="linear",
            )
        )
        previous_time = item.time_us
    if len(points) > 96:
        points = [points[index * (len(points) - 1) // 95] for index in range(96)]
    return CameraEffect(
        clip_id=clip.id,
        start_us=min_us,
        end_us=max_us,
        framing="face" if job.method == "face" else "subject",
        tracking=settings,
        safe_margin=safe_margin,
        transform=Transform(x=x, y=y, zoom=safe_zoom),
        keyframes=tuple(points),
    )

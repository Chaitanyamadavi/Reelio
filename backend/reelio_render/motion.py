import hashlib
import json
import logging
import os
import shutil
import signal
import subprocess
from collections.abc import Callable
from fractions import Fraction
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from reelio_core.errors import UnsupportedExport
from reelio_core.models import Project
from reelio_core.motion_models import Direction, MotionElement, TransitionKind
from reelio_core.scene_models import Brand, Scene

from .control import PROFILES, cache_limit, render_control
from .errors import RenderFailed
from .scene import SceneVideo, render_brand, scene_images, scene_videos

logger = logging.getLogger(__name__)
RENDER_ENTRY = Path(__file__).resolve().parents[2] / "renderer" / "render.mjs"
ReportProgress = Callable[[str, int], None]
MAX_FRAMES = 6000
MAX_FRAME_PIXELS = 8_000_000_000


class FrameWindow(BaseModel):
    start: int
    end: int


class RenderTransition(BaseModel):
    kind: TransitionKind
    direction: Direction
    colour: str
    start_us: int
    cut_us: int
    end_us: int
    outgoing: str
    incoming: str


class MotionManifest(BaseModel):
    version: Literal[1] = 1
    width: int
    height: int
    numerator: int
    denominator: int
    frames: int
    elements: tuple[MotionElement, ...]
    transitions: tuple[RenderTransition, ...]
    images: dict[UUID, str]
    windows: tuple[FrameWindow, ...]
    scenes: tuple[Scene, ...] = ()
    brand: Brand | None = None
    videos: dict[UUID, SceneVideo] = {}


def _first_frame(time: int, rate: Fraction) -> int:
    return max(0, ceil((2 * time - 1) * rate / 2_000_000))


def _time_at_frame(frame: int, rate: Fraction) -> int:
    value = frame * 1_000_000 / rate
    return (2 * value.numerator + value.denominator) // (2 * value.denominator)


def _transition_opacity(t: RenderTransition, time: int) -> float:
    if time < t.cut_us:
        return (time - t.start_us) / (t.cut_us - t.start_us)
    return (t.end_us - time) / (t.end_us - t.cut_us)


def colour_fades(manifest: MotionManifest) -> str | None:
    """Opaque colour at the join, matching the renderer's linear alpha on each side.

    A short sequence of frame-enabled boxes needs neither edge snapshots nor a
    browser. Keep larger manifests on the existing windowed overlay path.
    """
    if (
        manifest.elements
        or manifest.scenes
        or not manifest.transitions
        or any(t.kind != "fade_through_colour" for t in manifest.transitions)
        or sum(w.end - w.start for w in manifest.windows) > 384
    ):
        return None
    rate = Fraction(manifest.numerator, manifest.denominator)
    filters = []
    for t in manifest.transitions:
        for n in range(_first_frame(t.start_us, rate), _first_frame(t.end_us, rate)):
            time = _time_at_frame(n, rate)
            opacity = _transition_opacity(t, time)
            if opacity > 0:
                filters.append(
                    f"drawbox=color={t.colour}@{opacity:.8f}:t=fill:enable='eq(n,{n})'"
                )
    return ",".join(filters)


def plan_motion(
    project: Project,
    rate: Fraction,
    total_frames: int,
    duration_us: int,
    clip_starts: dict[UUID, int],
) -> MotionManifest | None:
    scenes = project.timeline.scenes
    if not (scenes or project.timeline.motion or project.timeline.transitions):
        return None
    windows = []

    def add_window(start: int, end: int) -> None:
        first = _first_frame(start, rate)
        last = min(total_frames, _first_frame(end, rate))
        if first >= last:
            raise UnsupportedExport(
                "A motion interval is too short to contain an output frame."
            )
        windows.append((first, last))

    for scene in scenes:
        add_window(scene.start_us, scene.end_us)
    for element in project.timeline.motion:
        if element.end_us > duration_us:
            raise UnsupportedExport(
                "A motion element extends beyond the exported timeline."
            )
        add_window(element.start_us, element.end_us)
    timed_transitions = project.timeline.transition_windows()
    transitions = []
    for transition in project.timeline.transitions:
        start, _boundary, end = timed_transitions[transition.id]
        cut_frame = clip_starts[transition.to_clip_id]
        cut = _time_at_frame(cut_frame, rate)
        if not _first_frame(start, rate) < cut_frame < _first_frame(end, rate):
            raise UnsupportedExport(
                "A transition needs at least one output frame on each side of its cut."
            )
        add_window(start, end)
        transitions.append(
            RenderTransition(
                kind=transition.kind,
                direction=transition.direction,
                colour=transition.colour,
                start_us=start,
                cut_us=cut,
                end_us=end,
                outgoing=f"edge-{transition.from_clip_id.hex}-last.png",
                incoming=f"edge-{transition.to_clip_id.hex}.png",
            )
        )
    merged: list[FrameWindow] = []
    for start, end in sorted(windows):
        if merged and start <= merged[-1].end:
            merged[-1].end = max(end, merged[-1].end)
        else:
            merged.append(FrameWindow(start=start, end=end))
    area = project.settings.resolution
    if project.timeline.canvas and min(area.width, area.height) >= 64:
        # Reflow normalized layers for delivery without rewriting authored scenes.
        scenes = tuple(
            scene.model_copy(update={"width": area.width, "height": area.height})
            for scene in scenes
        )
    frame_count = sum(item.end - item.start for item in merged)
    if (
        len(merged) > 32
        or frame_count > MAX_FRAMES
        or frame_count * area.width * area.height > MAX_FRAME_PIXELS
    ):
        raise UnsupportedExport(
            "Motion rendering exceeds the frame budget. Shorten the animations or lower the resolution."
        )
    return MotionManifest(
        width=area.width,
        height=area.height,
        numerator=rate.numerator,
        denominator=rate.denominator,
        frames=total_frames,
        elements=project.timeline.motion,
        transitions=tuple(transitions),
        images={
            asset_id: f"asset-{asset_id.hex}.png"
            for asset_id in sorted(
                {
                    item.properties.image_asset_id
                    for item in project.timeline.motion
                    if item.properties.image_asset_id is not None
                }
                | scene_images(
                    scenes,
                    {asset.id for asset in project.assets if asset.kind == "image"},
                )
            )
        },
        windows=tuple(merged),
        scenes=scenes,
        brand=render_brand(project) if scenes else None,
        videos=scene_videos(project) if scenes else {},
    )


def _chrome(*, renderer: bool = False) -> str:
    configured = (
        os.environ.get("REELIO_RENDER_CHROME") if renderer else None
    ) or os.environ.get("REELIO_CHROME")
    candidates = (
        (configured,)
        if configured
        else ("google-chrome", "chromium", "chromium-browser")
    )
    if os.name == "posix":
        candidates = (
            (
                *candidates,
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            )
            if not configured
            else candidates
        )
    for name in candidates:
        if name and (executable := shutil.which(name)):
            return executable
    raise RenderFailed(
        "Motion rendering requires a local Chrome or Chromium executable. Set REELIO_CHROME."
    )


def _status(path: Path) -> dict:
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError):
        return {}


def _stop_renderer(process: subprocess.Popen) -> None:
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    else:
        process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            process.kill()
        process.wait(timeout=3)


# Keep one completed set of frames for the most recent controlled render.
# The job scheduler serializes access, and hard links avoid copying PNG bytes.
_frame_cache: TemporaryDirectory | None = None
_frame_key: str | None = None


def _frame_signature(manifest: MotionManifest, work: Path) -> str:
    digest = hashlib.sha256(manifest.model_dump_json().encode())
    for source in (
        RENDER_ENTRY,
        RENDER_ENTRY.parent.parent / "package-lock.json",
        *sorted((RENDER_ENTRY.parent / "src").glob("*.tsx")),
        RENDER_ENTRY.parent / "src" / "motion.ts",
    ):
        if source.is_file():
            digest.update(source.read_bytes())
    for asset in sorted((work / "motion-assets").iterdir()):
        digest.update(asset.name.encode())
        with asset.open("rb") as source:
            digest.update(hashlib.file_digest(source, "sha256").digest())
    return digest.hexdigest()


def _link_frames(source: Path, destination: Path, manifest: MotionManifest) -> None:
    for index in range(len(manifest.windows)):
        name = f"motion-frames-{index}"
        shutil.copytree(source / name, destination / name, copy_function=os.link)


def _cached_frames(key: str, work: Path, manifest: MotionManifest) -> bool:
    if _frame_cache is None or _frame_key != key:
        return False
    cache = Path(_frame_cache.name)
    if cache.parent != work.parent:
        return False
    try:
        for index, window in enumerate(manifest.windows):
            folder = cache / f"motion-frames-{index}"
            frames = tuple(folder.glob("frame-*.png"))
            if len(frames) != window.end - window.start or any(
                frame.is_symlink() or not frame.is_file() or frame.stat().st_size < 64
                for frame in frames
            ):
                raise OSError("The rendered frame cache is incomplete.")
        _link_frames(cache, work, manifest)
    except OSError:
        for index in range(len(manifest.windows)):
            shutil.rmtree(work / f"motion-frames-{index}", ignore_errors=True)
        return False
    return True


def render_motion(
    manifest: MotionManifest, work: Path, deadline: float, progress: ReportProgress
) -> None:
    global _frame_cache, _frame_key

    control = render_control.get()
    if not control:
        _render_frames(manifest, work, deadline, progress)
        return
    control.check(work)
    key = _frame_signature(manifest, work)
    if _cached_frames(key, work, manifest):
        progress("Reusing motion graphics", 85)
        return
    if _frame_cache is not None:
        _frame_cache.cleanup()
        _frame_cache = None
        _frame_key = None
    _render_frames(manifest, work, deadline, progress)
    control.check(work)
    try:
        files = {}
        for file in work.glob("motion-frames-*/frame-*.png"):
            info = file.stat()
            files[info.st_dev, info.st_ino] = info.st_size
        if (
            sum(files.values()) > cache_limit("REELIO_MOTION_CACHE_MIB", 512)
            or not files
        ):
            return
        cache = TemporaryDirectory(prefix=".motion-cache-", dir=work.parent)
        try:
            _link_frames(work, Path(cache.name), manifest)
        except OSError:
            cache.cleanup()
        else:
            _frame_cache, _frame_key = cache, key
    except OSError:
        logger.debug("Could not retain reusable motion frames", exc_info=True)


def render_depth_motion(
    front: MotionManifest,
    behind: MotionManifest,
    work: Path,
    deadline: float,
    progress: ReportProgress,
) -> None:
    frames = sum(
        window.end - window.start
        for layer in (front, behind)
        for window in layer.windows
    )
    if frames > MAX_FRAMES or frames * front.width * front.height > MAX_FRAME_PIXELS:
        raise RenderFailed("The combined depth layers exceed the motion frame budget.")
    _render_frames(front, work, deadline, progress, behind=behind)


def _transition_frames(manifest, work, deadline, progress) -> bool:
    """Render simple transition windows with a single edge image in memory.

    Match CutTransition's opposite edge, centered scale and half-opacity
    dissolve. More complex layers stay on the browser renderer.
    """
    if (
        manifest.elements
        or manifest.scenes
        or not manifest.transitions
        or any(
            t.kind not in ("fade_through_colour", "crossfade", "scale", "wipe")
            for t in manifest.transitions
        )
        or sum(w.end - w.start for w in manifest.windows) > 384
        or manifest.width * manifest.height > 1080 * 1920
    ):
        return False
    try:
        import cv2
        import numpy as np
    except (ImportError, OSError):
        return False
    progress("Rendering transitions", 40)
    rate = Fraction(manifest.numerator, manifest.denominator)
    width, height = manifest.width, manifest.height
    control = render_control.get()
    edge = image = None
    for index, window in enumerate(manifest.windows):
        folder = work / f"motion-frames-{index}"
        folder.mkdir()
        for n in range(window.start, window.end):
            if control:
                control.check(work)
                control.check_memory()
            if monotonic() > deadline:
                raise RenderFailed("The motion renderer timed out.")
            time = _time_at_frame(n, rate)
            t = next(t for t in manifest.transitions if t.start_us <= time < t.end_us)
            opacity = _transition_opacity(t, time)
            frame = np.zeros((height, width, 4), dtype=np.uint8)
            if t.kind == "fade_through_colour":
                frame[:] = (*bytes.fromhex(t.colour[1:])[::-1], round(255 * opacity))
            else:
                before = time < t.cut_us
                name = t.incoming if before else t.outgoing
                if name != edge:
                    edge = name
                    image = cv2.imread(str(work / "motion-assets" / name))
                    if image is None or image.shape[:2] != (height, width):
                        raise RenderFailed("Could not load a transition edge.")
                scale = 0.7 + 0.3 * opacity if t.kind == "scale" else 1
                w, h = round(width * scale), round(height * scale)
                x, y = (width - w) // 2, (height - h) // 2
                region = frame[y : y + h, x : x + w]
                region[:, :, :3] = cv2.resize(image, (w, h)) if scale != 1 else image
                if t.kind == "wipe":
                    vertical = t.direction in ("up", "down")
                    alpha = region[:, :, 3]
                    if vertical:
                        alpha = alpha.T
                    if (t.direction in ("left", "up")) != before:
                        alpha = alpha[:, ::-1]
                    alpha[:, : round(alpha.shape[1] * opacity / 2)] = 255
                else:
                    region[:, :, 3] = round(255 * opacity / 2)
            if not cv2.imwrite(
                str(folder / f"frame-{n - window.start:06d}.png"), frame
            ):
                raise RenderFailed("Could not store a transition frame.")
    return True


def _render_frames(
    manifest: MotionManifest,
    work: Path,
    deadline: float,
    progress: ReportProgress,
    *,
    behind: MotionManifest | None = None,
) -> None:
    if behind is None and _transition_frames(manifest, work, deadline, progress):
        return
    node = shutil.which(os.environ.get("REELIO_NODE", "node"))
    if not node or not RENDER_ENTRY.is_file():
        raise RenderFailed(
            "Motion rendering requires Node.js and the Reelio renderer workspace."
        )
    control = render_control.get()
    threads = PROFILES[control.mode].motion_workers if control else None
    try:
        concurrency = threads or int(os.environ.get("REELIO_MOTION_CONCURRENCY", "1"))
    except ValueError as error:
        raise RenderFailed(
            "REELIO_MOTION_CONCURRENCY must be an integer from 1 to 4."
        ) from error
    if not 1 <= concurrency <= 4:
        raise RenderFailed("REELIO_MOTION_CONCURRENCY must be an integer from 1 to 4.")
    chrome = _chrome(renderer=True)
    (work / "motion.json").write_text(manifest.model_dump_json(), encoding="utf-8")
    if behind:
        (work / "behind" / "motion.json").write_text(
            behind.model_dump_json(), encoding="utf-8"
        )
    status_path = work / "motion-status.json"
    progress("Rendering motion graphics", 40)
    last_progress = 40
    with (
        TemporaryDirectory(prefix="reelio-chrome-") as browser_tmp,
        (work / "motion.log").open("w+b") as log,
    ):
        try:
            command = [node, str(RENDER_ENTRY), str(work), chrome, str(concurrency)]
            if behind:
                command.append("depth")
            if control:
                command = control.command(command)
            next_resource_check = 0.0
            with subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=os.name == "posix",
                env=os.environ
                | {"TMPDIR": browser_tmp, "TEMP": browser_tmp, "TMP": browser_tmp},
            ) as process:
                while process.poll() is None:
                    if control:
                        try:
                            control.check()
                            now = monotonic()
                            if now >= next_resource_check:
                                control.check(work)
                                # An active single-worker scene already owns its
                                # bounded PNG/video working set. Keep the larger
                                # startup reserve for new jobs and parallel renders.
                                control.check_memory(
                                    floor_mib=128
                                    if control.mode == "eco" and concurrency == 1
                                    else 384
                                )
                                next_resource_check = now + 1
                        except RenderFailed:
                            _stop_renderer(process)
                            raise
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        _stop_renderer(process)
                        raise RenderFailed("The motion renderer timed out.")
                    try:
                        process.wait(timeout=min(0.25, remaining))
                    except subprocess.TimeoutExpired:
                        report = _status(status_path)
                        if report.get("stage") == "failed":
                            _stop_renderer(process)
                            break
                        if report.get("stage") == "frames":
                            percent = 40 + round(45 * report["progress"])
                            if percent > last_progress:
                                progress("Rendering motion graphics", percent)
                                last_progress = percent
                report = _status(status_path)
                if process.returncode or report.get("stage") != "complete":
                    log.seek(max(0, log.tell() - 3000))
                    logger.warning(
                        "Remotion failed: %s", log.read().decode(errors="replace")
                    )
                    if report.get("code") == "browser":
                        raise RenderFailed(
                            "Could not start Chrome for motion rendering."
                        )
                    if report.get("code") == "bundle" or not report:
                        raise RenderFailed(
                            "Could not prepare the Remotion renderer. Run npm ci and check the renderer installation."
                        )
                    raise RenderFailed("Remotion could not render the motion frames.")
        except OSError as error:
            raise RenderFailed("Could not launch the local motion renderer.") from error

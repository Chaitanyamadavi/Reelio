import logging
import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import BinaryIO
from uuid import UUID

from reelio_core.audio_models import AudioMix
from reelio_core.camera import apply_layout, output_resolution
from reelio_core.camera_models import CameraEffect, FramingOverride, OutputLayout
from reelio_core.canvas import camera_for, canvas_size
from reelio_core.cut import clip_duration, clip_end, ordered_clips, validate_no_overlaps
from reelio_core.errors import InvalidEdit, UnsupportedExport
from reelio_core.models import MediaAsset, Project, Resolution, TextStyle
from reelio_core.probe import IMAGE_FORMATS
from reelio_core.recipe import SpeedRamp
from reelio_core.typography import TextOccurrence, resolve_text
from reelio_core.visual_models import VideoBackground, VisualSettings

from .audio import RATE as AUDIO_RATE
from .audio import mix_graph, prepare_audio
from .background import compose_background
from .camera import camera_filters
from .control import PROFILES, render_control
from .errors import HardwareEncodingFailed, RenderFailed
from .motion import (
    MotionManifest,
    ReportProgress,
    colour_fades,
    plan_motion,
    render_depth_motion,
    render_motion,
)
from .retime import ramp_filters
from .scene import scene_mix
from .shorts import compose, window_size
from .subtitles import ass_tick, build_ass
from .visual import clip_visual_filters, render_clip_mask, restore_subject

logger = logging.getLogger(__name__)
MAX_DURATION_US = 2 * 60 * 60 * 1_000_000


@dataclass(frozen=True)
class Segment:
    start_frame: int
    end_frame: int
    asset: MediaAsset | None = None
    source_start_us: int = 0
    source_duration_us: int = 0
    clip_id: UUID | None = None
    camera: CameraEffect | None = None
    ramp: SpeedRamp | None = None
    stabilize: bool = False
    framing: FramingOverride | None = None

    @property
    def frames(self) -> int:
        return self.end_frame - self.start_frame


@dataclass(frozen=True)
class RenderPlan:
    resolution: Resolution
    rate: Fraction
    segments: tuple[Segment, ...]
    text: tuple[TextOccurrence, ...] = ()
    motion: MotionManifest | None = None
    audio: AudioMix | None = None
    visual: VisualSettings | None = None
    behind_text: tuple[TextOccurrence, ...] = ()
    behind_motion: MotionManifest | None = None
    original_frame: bool = False
    caption_resolution: Resolution | None = None
    layout: OutputLayout | None = None
    canvas: Resolution | None = None
    minimum_us: int = 0
    background: VideoBackground | None = None
    background_duration: int = 0
    automated: bool = False


def _round(value: Fraction) -> int:
    return (2 * value.numerator + value.denominator) // (2 * value.denominator)


def _seconds(microseconds: int) -> str:
    return f"{microseconds // 1_000_000}.{microseconds % 1_000_000:06d}"


def with_source_rate(project: Project, assets: list[MediaAsset]) -> Project:
    """Use one native frame clock where supported, keeping the saved project unchanged."""
    rates = {a.frame_rate for a in assets if a.frame_rate}
    if len(rates) != 1:
        return project
    native = next(iter(rates))
    if not (
        1 <= native.numerator / native.denominator <= 120
        and native.numerator <= 1_000_000
    ):
        return project
    settings = project.settings.model_copy(update={"frame_rate": native})
    return project.model_copy(update={"settings": settings})


def build_plan(
    project: Project,
    *,
    resolution: Resolution | None = None,
    audio_only: bool = False,
    original_frame: bool = False,
    layout: OutputLayout | None = None,
    minimum_us: int = 0,
) -> RenderPlan:
    template = (
        project.timeline.production
        if not (original_frame or audio_only or layout)
        else None
    )
    if template and template.layout:
        project = apply_layout(project, "9:16", template.layout)
        if not project.timeline.background:
            layout = template.layout
    tracks = project.timeline.tracks
    mix = scene_mix(project)
    scene_end = max((scene.end_us for scene in project.timeline.scenes), default=0)
    audio_end = (
        max((clip.end for track in mix.tracks for clip in track.clips), default=0)
        if mix
        else 0
    )
    if max(audio_end, scene_end) > MAX_DURATION_US:
        raise UnsupportedExport(
            "Scenes or audio extend beyond the two-hour export limit."
        )
    if not (audio_end or scene_end) and (not tracks or not tracks[0].clips):
        raise UnsupportedExport(
            "Add a scene, a clip to the primary track, or an audio clip before exporting."
        )
    if any(track.clips for track in tracks[1:]):
        raise UnsupportedExport("Export supports clips on the primary track only.")
    try:
        validate_no_overlaps(project.timeline)
    except InvalidEdit as error:
        raise UnsupportedExport(str(error)) from error

    if original_frame:
        # Render the saved cut on its source canvas. The draft, audio mix,
        # frame clock and source-relative caption timings stay unchanged.
        sources = {clip.asset_id for clip in tracks[0].clips} if tracks else set()
        source = next((asset for asset in project.assets if asset.id in sources), None)
        if len(sources) != 1 or not source or not source.resolution:
            raise UnsupportedExport(
                "Original quality needs one video with known dimensions. Choose Vertical Short."
            )
        resolution = source.resolution
        timeline = project.timeline.model_copy(
            update={"camera": (), "output_aspect_ratio": None}
        )
        project = project.model_copy(update={"timeline": timeline})
    caption_resolution = (
        resolution
        if original_frame
        else output_resolution(
            project.settings.resolution, project.timeline.output_aspect_ratio
        )
    )
    if template:
        caption_resolution = Resolution(
            width=template.width, height=template.width * 16 // 9
        )
    background = (
        project.timeline.background
        if not (original_frame or audio_only or layout)
        else None
    )
    if background:
        caption_resolution = Resolution(
            width=background.width, height=background.width * 16 // 9
        )
    settings = project.timeline.canvas if not (original_frame or audio_only) else None
    if settings:
        caption_resolution = canvas_size(project)
    if background or template or settings:
        # Single-clock sources keep their native rational frame rate. Mixed
        # clocks keep the project's chosen rate.
        used = {clip.asset_id for track in tracks for clip in track.clips}
        project = with_source_rate(project, [a for a in project.assets if a.id in used])
    resolution = resolution or caption_resolution
    canvas = None
    if layout and (layout.showcase or layout.facecam_id):
        canvas = resolution
        if layout.showcase:
            clips = tracks[0].clips if tracks else ()
            size = next(
                (
                    a.resolution
                    for a in project.assets
                    if clips and a.id == clips[0].asset_id
                ),
                None,
            )
            if not size:
                raise UnsupportedExport("Showcase needs a video with known dimensions.")
            resolution = window_size(canvas, size, layout)
            caption_resolution = window_size(caption_resolution, size, layout)
    if resolution != project.settings.resolution:
        project = project.model_copy(
            update={
                "settings": project.settings.model_copy(
                    update={"resolution": resolution}
                )
            }
        )
    width, height = resolution.width, resolution.height
    if (
        width % 2
        or height % 2
        or max(width, height) > 3840
        or width * height > 3840 * 2160
    ):
        raise UnsupportedExport(
            "Export requires even dimensions within 4K UHD pixel limits."
        )
    rate = Fraction(
        project.settings.frame_rate.numerator, project.settings.frame_rate.denominator
    )
    if not 1 <= rate <= 120 or rate.numerator > 1_000_000:
        raise UnsupportedExport(
            "Export requires a supported frame rate between 1 and 120 fps."
        )
    clips = ordered_clips(tracks[0]) if tracks else ()
    picture_end = clip_end(clips[-1]) if clips else 0
    if len(clips) > 200 or picture_end > MAX_DURATION_US:
        raise UnsupportedExport(
            "Export supports up to 200 clips and two hours of timeline duration."
        )

    assets = {asset.id: asset for asset in project.assets}
    cameras = {item.clip_id: item for item in project.timeline.camera}
    state = project.timeline.production
    recipe = state.recipe if state else None
    ramps = {r.clip_id: r for r in state.ramps} if recipe else {}
    segments = []
    clip_starts = {}
    cursor = 0
    for clip in clips:
        frame = (
            None
            if original_frame or audio_only
            else clip.framing or (settings.framing if settings else None)
        )
        camera = camera_for(clip, frame, cameras.get(clip.id))
        if camera and camera.framing == "split":
            frame = None
        asset = assets[clip.asset_id]
        if asset.kind != "video" or asset.duration_us is None:
            raise UnsupportedExport(
                "Export requires video clips with a known source duration."
            )
        start = _round(clip.timeline_start_us * rate / 1_000_000)
        end = _round(clip_end(clip) * rate / 1_000_000)
        if end <= start:
            raise UnsupportedExport(
                "A clip is too short to contain an output frame at this frame rate."
            )
        if start > cursor:
            segments.append(Segment(cursor, start))
        segments.append(
            Segment(
                start,
                end,
                asset,
                clip.source_start_us,
                clip_duration(clip),
                clip.id,
                None
                if background and not recipe and (not frame or frame.mode == "inherit")
                else camera,
                ramps.get(clip.id),
                bool(
                    recipe and recipe.stabilize and not (audio_only or original_frame)
                ),
                frame,
            )
        )
        clip_starts[clip.id] = start
        cursor = end
    duration = max(picture_end, audio_end, scene_end)
    end_frame = max(cursor, _round(duration * rate / 1_000_000))
    if end_frame > cursor:
        segments.append(Segment(cursor, end_frame))
    if not segments:
        raise UnsupportedExport("The timeline is shorter than one frame.")
    if any(
        item.asset_id is None and item.end_us > duration
        for item in project.timeline.text
    ):
        raise UnsupportedExport("A text element extends beyond the exported timeline.")
    text = resolve_text(project.timeline)
    # Core installations can render simple title shots without Chromium.
    # Keep the authored scenes intact in the project and history.
    graphics = []
    for scene in project.timeline.scenes:
        if scene.title_animation is None or any(
            layer.kind not in {"text", "audio"} for layer in scene.layers
        ):
            graphics.append(scene)
            continue
        for layer in scene.layers:
            if layer.kind != "text" or not layer.text.strip():
                continue
            start = max(0, layer.start_us - scene.content_offset_us)
            end = min(
                scene.duration_us,
                (layer.end_us or scene.content_duration_us or scene.duration_us)
                - scene.content_offset_us,
            )
            if end <= start:
                continue
            text += (
                TextOccurrence(
                    element_id=layer.id,
                    text=layer.text,
                    start_us=scene.start_us + start,
                    end_us=scene.start_us + end,
                    style=TextStyle(
                        font_weight="bold",
                        font_size=layer.font_size or 44,
                        animation=scene.title_animation,
                        x=max(0, min(100, round(layer.transform.x))),
                        y=max(0, min(100, round(layer.transform.y))),
                        colour=layer.colour or "#FFFFFF",
                    ),
                ),
            )
    if len(graphics) != len(project.timeline.scenes):
        project = project.model_copy(
            update={
                "timeline": project.timeline.model_copy(
                    update={"scenes": tuple(graphics)}
                )
            }
        )
    if any(ass_tick(item.end_us) <= ass_tick(item.start_us) for item in text):
        raise UnsupportedExport("A visible text interval is too short for ASS timing.")
    visual = project.timeline.visual
    behind_text = ()
    behind_motion = None
    depth = visual.behind if visual else ()
    if depth:
        text_ids = {item.element_id for item in depth if item.kind == "text"}
        motion_ids = {item.element_id for item in depth if item.kind == "motion"}
        behind_text = tuple(item for item in text if item.element_id in text_ids)
        text = tuple(item for item in text if item.element_id not in text_ids)
        if motion_ids:
            original = project.timeline
            behind_project = project.model_copy(
                update={
                    "timeline": original.model_copy(
                        update={
                            "motion": tuple(
                                item
                                for item in original.motion
                                if item.id in motion_ids
                            ),
                            "transitions": (),
                            "scenes": (),
                        }
                    )
                }
            )
            behind_motion = plan_motion(
                behind_project, rate, end_frame, duration, clip_starts
            )
            project = project.model_copy(
                update={
                    "timeline": original.model_copy(
                        update={
                            "motion": tuple(
                                item
                                for item in original.motion
                                if item.id not in motion_ids
                            ),
                        }
                    )
                }
            )
    motion = (
        None
        if audio_only
        else plan_motion(project, rate, end_frame, duration, clip_starts)
    )
    return RenderPlan(
        resolution,
        rate,
        tuple(segments),
        text,
        motion,
        mix,
        visual,
        behind_text,
        behind_motion,
        original_frame,
        caption_resolution,
        layout,
        canvas,
        minimum_us,
        background,
        assets[background.asset_id].duration_us
        if background and background.mode == "video"
        else 0,
        automated=bool(project.timeline.production),
    )


def _run(
    executable: str,
    arguments: list[str],
    deadline: float,
    source: BinaryIO | None = None,
    *,
    cwd: Path | None = None,
    watch: Path | None = None,
    on_time: Callable[[int], None] | None = None,
) -> None:
    control = render_control.get()
    if control:
        control.check()
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise RenderFailed("The export timed out.")
    try:
        if control and not shutil.which(executable):
            raise FileNotFoundError(executable)
        args = [
            executable,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-xerror",
            "-n",
            *(["-progress", "pipe:1", "-stats_period", "1"] if on_time else []),
            *arguments,
        ]
        if control:
            args = control.command(args)
        with subprocess.Popen(
            args,
            cwd=cwd,
            stdin=source if source is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE if on_time else subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        ) as process:
            next_resource_check = monotonic() + 1
            previous_time = -1
            while True:
                try:
                    _, stderr = process.communicate(
                        timeout=min(0.25, max(0, deadline - monotonic()))
                    )
                    break
                except subprocess.TimeoutExpired as pending:
                    now = monotonic()
                    try:
                        if control:
                            control.check()
                            if now >= next_resource_check:
                                control.check(watch)
                                # The active Eco subprocess already holds its decoder
                                # and encoder buffers. Keep the larger startup reserve.
                                control.check_memory(
                                    floor_mib=128 if control.mode == "eco" else None
                                )
                                next_resource_check = now + 1
                        if now >= deadline:
                            raise RenderFailed("The export timed out.")
                    except RenderFailed:
                        process.kill()
                        process.communicate()
                        raise
                    if on_time and pending.output:
                        times = re.findall(
                            rb"^out_time_us=(\d+)$", pending.output, re.M
                        )
                        if times and (current_time := int(times[-1])) > previous_time:
                            previous_time = current_time
                            on_time(current_time)
            returncode = process.returncode
    except (FileNotFoundError, PermissionError) as error:
        raise RenderFailed(
            "Install FFmpeg with libx264 and AAC support and make it available on PATH."
        ) from error
    except OSError as error:
        raise RenderFailed("FFmpeg could not be started.") from error
    if returncode:
        if "h264_nvenc" in arguments:
            raise HardwareEncodingFailed(
                "The NVIDIA encoder could not complete the export."
            )
        if b"No such filter: 'ass'" in stderr:
            raise RenderFailed("Caption export requires an FFmpeg build with libass.")
        if b"Unknown encoder" in stderr or b"Protocol not found" in stderr:
            raise RenderFailed("FFmpeg must support the fd protocol, libx264, and AAC.")
        logger.warning(
            "FFmpeg export error: %s", stderr[-2000:].decode(errors="replace")
        )
        raise RenderFailed(
            "FFmpeg could not render the timeline. A source file may be corrupt or unsupported."
        )


def _threads() -> str:
    control = render_control.get()
    return str(PROFILES[control.mode].threads) if control else "2"


def _encode_options(*, hardware_eligible: bool) -> list[str]:
    control = render_control.get()
    if hardware_eligible and control and control.hardware:
        return [
            "-c:v",
            "h264_nvenc",
            "-preset",
            "p4",
            "-rc",
            "vbr",
            "-cq",
            "20",
            "-b:v",
            "0",
            "-bf",
            "0",
        ]
    return [
        "-c:v",
        "libx264",
        "-threads",
        _threads(),
        "-preset",
        "veryfast",
        "-crf",
        "20",
        "-bf",
        "0",
    ]


def _can_inline_captions(plan: RenderPlan) -> bool:
    # A single source starting at zero shares the timeline clock after the fps
    # and trim filters. Layered work still needs the final composite in order.
    return (
        bool(plan.text)
        and len(plan.segments) == 1
        and plan.segments[0].asset is not None
        and plan.segments[0].start_frame == 0
        and not (plan.visual or plan.motion or plan.behind_motion or plan.behind_text)
    )


def _render_segment(
    plan: RenderPlan,
    segment: Segment,
    video: Path,
    audio: Path,
    media_path: Callable[[UUID], Path],
    executable: str,
    deadline: float,
    on_time: Callable[[int], None] | None,
    visual_dir: Path | None = None,
    mask_path: Path | None = None,
    *,
    inline_captions: bool = False,
) -> None:
    width, height = plan.resolution.width, plan.resolution.height
    rate = f"{plan.rate.numerator}/{plan.rate.denominator}"
    args = ["-filter_threads", "1", "-abort_on", "empty_output_stream"]
    if segment.asset is None:
        args += ["-f", "lavfi", "-i", f"color=c=black:s={width}x{height}:r={rate}"]
    else:
        args += [
            "-ss",
            _seconds(segment.source_start_us),
            "-protocol_whitelist",
            "fd",
            "-format_whitelist",
            "mov,matroska,ogg",
            "-threads",
            _threads(),
            "-i",
            "fd:",
        ]
    mix = plan.audio
    has_source = bool(
        segment.asset
        and segment.asset.has_audio
        and (not mix or (not mix.source_mute and segment.clip_id not in mix.detached))
    )
    audio_stream = "0:a:0"
    if not has_source:
        args += ["-f", "lavfi", "-i", f"anullsrc=r={AUDIO_RATE}:cl=stereo"]
        audio_stream = "1:a:0"
    samples = _round(segment.end_frame * AUDIO_RATE / plan.rate) - _round(
        segment.start_frame * AUDIO_RATE / plan.rate
    )
    source_duration = _seconds(segment.source_duration_us)
    video_trim = f"trim=end={source_duration}," if segment.asset is not None else ""
    audio_trim = f"atrim=end={source_duration}," if has_source else ""
    if segment.ramp:
        video_speed, audio_speed = ramp_filters(
            segment.ramp,
            segment.source_start_us,
            segment.source_duration_us,
            AUDIO_RATE,
        )
        video_trim += video_speed
        if has_source:
            audio_trim += audio_speed
    if segment.stabilize:
        # One-pass block motion compensation before either portrait layer.
        video_trim += "deshake=rx=16:ry=16:edge=mirror:blocksize=8:search=less,"
    background_inputs = []
    framing_mode = segment.framing.mode if segment.framing else "inherit"
    composite = segment.asset and (
        framing_mode == "manual"
        or plan.background
        and framing_mode in ("inherit", "fit")
    )
    if composite:
        background_inputs, framing = compose_background(
            plan, segment, video.parent, media_path, 1 if has_source else 2
        )
        args += background_inputs
    elif plan.original_frame and segment.asset:
        # FFmpeg autorotates on decode. Keep the entire upright raster and its
        # pixel aspect ratio, including anamorphic sources.
        framing = "format=yuv420p"
    elif framing_mode == "stretch" and segment.asset:
        framing = f"scale={width}:{height},setsar=1,format=yuv420p"
    elif segment.camera:
        source_size = segment.asset.resolution if segment.asset else None
        framing = camera_filters(
            segment.camera,
            width,
            height,
            plan.rate,
            segment.source_start_us,
            source_size.width / source_size.height if source_size else width / height,
        )
    else:
        framing = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease:"
            f"force_divisible_by=2,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p"
        )
    # Generated cuts may never use a cloned tail to satisfy the duration floor.
    verify = plan.minimum_us and segment.asset is not None
    padding = "" if verify else f"tpad=stop_mode=clone:stop={segment.frames},"
    video_filters = (
        f"{video_trim}fps=fps={rate}:start_time=0:eof_action=pass,{framing},"
        f"{padding}trim=end_frame={segment.frames}"
    )
    counts = video.with_suffix(".frames")
    if verify:
        args += ["-stats_mux_pre:v", str(counts), "-stats_mux_pre_fmt:v", "{n}"]
    if inline_captions:
        video_filters += ",ass=captions.ass"
    filter_options = ["-vf", video_filters]
    if segment.camera:
        # Dense keyframe expressions can exceed the OS's per-argument limit.
        script = video.with_suffix(".filters")
        script.write_text(video_filters, encoding="ascii")
        filter_options = ["-filter_script:v", str(script)]
    audio_filters = f"aresample={AUDIO_RATE}:async=1:first_pts=0,{audio_trim}apad,atrim=end_sample={samples}"
    if has_source and mix and mix.source_cut_fade_us:
        fade = min(
            samples // 2,
            _round(Fraction(mix.source_cut_fade_us * AUDIO_RATE, 1_000_000)),
        )
        if fade:
            audio_filters += (
                f",afade=t=in:ns={fade},afade=t=out:ss={samples - fade}:ns={fade}"
            )
    picture = "0:V:0"
    work = video.parent if inline_captions else None
    if (
        plan.visual
        and segment.asset is not None
        and (
            any(item.clip_id in (None, segment.clip_id) for item in plan.visual.grades)
            or any(
                item.clip_id == segment.clip_id
                for item in (*plan.visual.effects, *plan.visual.masks)
            )
        )
    ):
        work = video.parent
        inputs, graph, label = clip_visual_filters(
            plan,
            segment,
            video_filters,
            visual_dir,
            work,
            mask_path,
            media_path,
            (1 if has_source else 2) + background_inputs.count("-i"),
        )
        args += inputs
        script = video.with_suffix(".visual")
        script.write_text(";".join(graph), encoding="ascii")
        filter_options = [
            "-filter_complex_threads",
            "1",
            "-filter_complex_script",
            str(script),
        ]
        picture = f"[{label}]"
    elif composite:
        script = video.with_suffix(".background")
        script.write_text(f"[0:V:0]{video_filters}[portrait]", encoding="ascii")
        filter_options = [
            "-filter_complex_threads",
            "1",
            "-filter_complex_script",
            str(script),
        ]
        picture = "[portrait]"
    args += [
        "-map",
        picture,
        "-map_metadata",
        "-1",
        *filter_options,
        *_encode_options(hardware_eligible=plan.motion is None and not plan.text),
        "-fps_mode",
        "passthrough",
        "-frames:v",
        str(segment.frames),
        "-video_track_timescale",
        str(plan.rate.numerator),
        str(video),
        "-map",
        audio_stream,
        "-af",
        audio_filters,
        "-ac",
        "2",
        "-f",
        "s16le",
        str(audio),
    ]
    if segment.asset is None:
        _run(executable, args, deadline, watch=video.parent, on_time=on_time)
    else:
        with media_path(segment.asset.id).open("rb") as source:
            _run(
                executable,
                args,
                deadline,
                source,
                cwd=work,
                watch=video.parent,
                on_time=on_time,
            )
    if verify:
        with counts.open() as packets:
            if sum(1 for _ in packets) != segment.frames:
                raise RenderFailed(
                    "The source ended before the selected cut. Choose another 15-second range."
                )
    if audio.stat().st_size != samples * 4:
        raise RenderFailed("FFmpeg returned an incomplete audio segment.")


def _motion_assets(
    plan: RenderPlan,
    work: Path,
    media_path: Callable[[UUID], Path],
    executable: str,
    deadline: float,
) -> None:
    motion = plan.motion
    if motion is None:
        return
    assets = work / "motion-assets"
    assets.mkdir(exist_ok=True)
    for asset_id, filename in motion.images.items():
        if (assets / filename).is_file():
            continue
        with media_path(asset_id).open("rb") as source:
            _run(
                executable,
                [
                    "-protocol_whitelist",
                    "fd",
                    "-format_whitelist",
                    ",".join(sorted(IMAGE_FORMATS)),
                    "-threads",
                    _threads(),
                    "-i",
                    "fd:",
                    "-map",
                    "0:V:0",
                    "-frames:v",
                    "1",
                    "-vf",
                    f"scale={motion.width}:{motion.height}:force_original_aspect_ratio=decrease",
                    "-pix_fmt",
                    "rgba",
                    "-threads",
                    "1",
                    "-update",
                    "1",
                    str(assets / filename),
                ],
                deadline,
                source,
            )
    for video in motion.videos.values():
        destination = assets / video.filename
        # Stage a bounded, local media range for Remotion's frame extractor.
        fps = max(1, _round(plan.rate))
        with media_path(video.asset_id).open("rb") as source:
            _run(
                executable,
                [
                    "-protocol_whitelist",
                    "fd",
                    "-format_whitelist",
                    "mov,matroska,ogg",
                    "-threads",
                    _threads(),
                    "-ss",
                    _seconds(video.start_us),
                    "-i",
                    "fd:",
                    "-map",
                    "0:V:0",
                    "-an",
                    "-t",
                    _seconds(max(video.duration_us, 1_000_000 // fps + 1)),
                    "-vf",
                    f"scale={motion.width}:{motion.height}:force_original_aspect_ratio=decrease:force_divisible_by=2,fps={fps},tpad=stop_mode=clone:stop_duration=0.1",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-pix_fmt",
                    "yuv420p",
                    "-threads",
                    _threads(),
                    "-movflags",
                    "+faststart",
                    str(destination),
                ],
                deadline,
                source,
                watch=work,
            )
    snapshots = {
        name
        for transition in motion.transitions
        for name in (transition.outgoing, transition.incoming)
    }
    for index, segment in enumerate(plan.segments):
        if segment.clip_id is None:
            continue
        for suffix, frame in (("", 0), ("-last", segment.frames - 1)):
            name = f"edge-{segment.clip_id.hex}{suffix}.png"
            if name not in snapshots:
                continue
            seek = int(frame * 1_000_000 / plan.rate)
            _run(
                executable,
                [
                    "-ss",
                    _seconds(seek),
                    "-threads",
                    _threads(),
                    "-i",
                    str(work / f"segment-{index}.mp4"),
                    "-map",
                    "0:V:0",
                    "-frames:v",
                    "1",
                    "-threads",
                    "1",
                    "-update",
                    "1",
                    str(assets / name),
                ],
                deadline,
            )


def _picture_options(
    plan: RenderPlan,
    work: Path,
    media_path: Callable[[UUID], Path],
    executable: str,
    deadline: float,
    progress: ReportProgress,
    masks: Path | None = None,
) -> tuple[list[str], str, list[str], list[str]]:
    overlays = plan.motion or plan.text or plan.behind_text or plan.behind_motion
    if not overlays and not plan.canvas:
        return [], "0:v:0", ["-c:v", "copy"], []

    encode = [
        *_encode_options(hardware_eligible=True),
        "-fps_mode",
        "passthrough",
        "-pix_fmt",
        "yuv420p",
    ]
    inputs, graph = [], []
    next_input = 2
    source = "0:v"
    paired = plan.motion is not None and plan.behind_motion is not None
    behind_folder = work / "behind"
    if plan.behind_motion:
        behind_folder.mkdir()
    if paired:
        _motion_assets(plan, work, media_path, executable, deadline)
        _motion_assets(
            replace(plan, motion=plan.behind_motion),
            work,
            media_path,
            executable,
            deadline,
        )
        render_depth_motion(plan.motion, plan.behind_motion, work, deadline, progress)

    def overlay_motion(
        manifest: MotionManifest | None, folder: Path, prefix: str, source: str
    ) -> str:
        nonlocal next_input
        if manifest is None:
            return source
        if not paired:
            if fades := colour_fades(manifest):
                graph.append(f"[{source}]{fades}[{prefix}faded]")
                return f"{prefix}faded"
            _motion_assets(
                replace(plan, motion=manifest), folder, media_path, executable, deadline
            )
            render_motion(manifest, folder, deadline, progress)
        for index, window in enumerate(manifest.windows):
            layer = f"{prefix}{index}"
            inputs.extend(
                (
                    "-framerate",
                    f"{plan.rate.numerator}/{plan.rate.denominator}",
                    "-start_number",
                    "0",
                    # PNG opacity can change the decoder's pixel format midstream.
                    "-reinit_filter",
                    "0",
                    "-threads",
                    _threads(),
                    "-i",
                    str(folder / f"motion-frames-{index}" / "frame-%06d.png"),
                )
            )
            graph.extend(
                (
                    f"[{next_input}:v]format=rgba,setpts=PTS+{window.start}[{layer}]",
                    f"[{source}][{layer}]overlay=eof_action=pass:repeatlast=0[{layer}picture]",
                )
            )
            source = f"{layer}picture"
            next_input += 1
        return source

    if plan.behind_text or plan.behind_motion:
        inputs.extend(("-f", "concat", "-safe", "1", "-threads", "1", "-i", str(masks)))
        graph.extend(
            (
                f"[{next_input}:v]settb={plan.rate.denominator}/{plan.rate.numerator},setpts=N[subjectmatte]",
                "[0:v]split[depthbase][depthsource]",
            )
        )
        next_input += 1
        source = "depthbase"
        if plan.behind_motion:
            source = overlay_motion(
                plan.behind_motion, behind_folder, "behindmotion", source
            )
        if plan.behind_text:
            (work / "behind.ass").write_text(
                build_ass(plan.behind_text, plan.caption_resolution or plan.resolution),
                encoding="utf-8",
            )
            graph.append(f"[{source}]ass=behind.ass[behindtext]")
            source = "behindtext"
        restore_subject(graph, source, "depthsource", "subjectmatte", "depthpicture")
        source = "depthpicture"

    source = overlay_motion(plan.motion, work, "motion", source)
    if plan.text:
        (work / "captions.ass").write_text(
            build_ass(plan.text, plan.caption_resolution or plan.resolution),
            encoding="utf-8",
        )
        graph.append(f"[{source}]ass=captions.ass[captioned]")
        source = "captioned"
    if plan.canvas:

        def run(args, stream):
            _run(executable, args, deadline, stream, watch=work)

        source = compose(plan, work, media_path, run, inputs, graph, source)
    return inputs, f"[{source}]", encode, graph


def render_mp4(
    plan: RenderPlan,
    media_path: Callable[[UUID], Path],
    output: Path,
    executable: str = "ffmpeg",
    *,
    progress: ReportProgress | None = None,
    visual_dir: Path | None = None,
) -> None:
    control = render_control.get()
    if control:
        control.check()
        control.check_memory()
    report = (
        progress
        or (control.progress if control else None)
        or (lambda _stage, _percent: None)
    )
    deadline = monotonic() + 20 * 60
    with TemporaryDirectory(prefix=".render-", dir=output.parent) as directory:
        work = Path(directory)
        manifest = ["ffconcat version 1.0"]
        mask_manifest = ["ffconcat version 1.0"]
        depth = bool(plan.behind_text or plan.behind_motion)
        inline_captions = _can_inline_captions(plan)
        if inline_captions:
            (work / "captions.ass").write_text(
                build_ass(plan.text, plan.caption_resolution or plan.resolution),
                encoding="utf-8",
            )
            # Keep the caller's plan intact for retries. The final mux can
            # stream-copy the captioned picture and still mix audio normally.
            plan = replace(plan, text=())
        with (work / "audio.pcm").open("xb") as audio:
            for index, segment in enumerate(plan.segments):
                if control:
                    control.check(work)
                    control.check_memory()
                report(
                    "Preparing video and audio", round(35 * index / len(plan.segments))
                )
                video = work / f"segment-{index}.mp4"
                pcm = work / "segment.pcm"
                segment_us = _round(segment.frames * 1_000_000 / plan.rate)

                def segment_progress(time_us: int) -> None:
                    fraction = min(1, time_us / segment_us)
                    report(
                        "Preparing video and audio",
                        round(35 * (index + fraction) / len(plan.segments)),
                    )

                mask_path = None
                if plan.visual:
                    mask = next(
                        (
                            item
                            for item in plan.visual.masks
                            if item.clip_id == segment.clip_id
                        ),
                        None,
                    )
                    background = mask and (
                        mask.background_color
                        or mask.background_asset_id
                        or any(
                            item.clip_id == segment.clip_id
                            and item.kind == "background-blur"
                            for item in plan.visual.effects
                        )
                    )
                    if depth or background:
                        mask_path = work / f"mask-{index}.mkv"
                        render_clip_mask(
                            plan,
                            segment,
                            mask,
                            media_path,
                            mask_path,
                            visual_dir,
                            executable,
                            deadline,
                            lambda stage, _p: report(
                                stage, round(35 * index / len(plan.segments))
                            ),
                        )
                _render_segment(
                    plan,
                    segment,
                    video,
                    pcm,
                    media_path,
                    executable,
                    deadline,
                    segment_progress if control else None,
                    visual_dir,
                    mask_path,
                    inline_captions=inline_captions,
                )
                with pcm.open("rb") as samples:
                    shutil.copyfileobj(samples, audio)
                pcm.unlink()
                end = _round(segment.end_frame * 1_000_000 / plan.rate)
                start = _round(segment.start_frame * 1_000_000 / plan.rate)
                manifest += [f"file {video.name}", f"duration {_seconds(end - start)}"]
                if depth:
                    mask_manifest += [
                        f"file {mask_path.name}",
                        f"duration {_seconds(end - start)}",
                    ]
        masks = None
        if depth:
            masks = work / "masks.ffconcat"
            masks.write_text("\n".join(mask_manifest) + "\n", encoding="ascii")
        concat = work / "segments.ffconcat"
        concat.write_text("\n".join(manifest) + "\n", encoding="ascii")
        result = work / "result.mp4"
        audio_tracks = []
        final_samples = _round(plan.segments[-1].end_frame * AUDIO_RATE / plan.rate)
        if plan.audio:

            def run_audio(args, source=None):
                _run(executable, args, deadline, source, watch=work)

            audio_tracks = prepare_audio(
                plan.audio, work, final_samples, media_path, run_audio, report
            )

        picture_input, picture_stream, video_options, graph = _picture_options(
            plan, work, media_path, executable, deadline, report, masks
        )
        audio_input, audio_stream, audio_graph = [], "1:a:0", []
        if plan.audio:
            first_audio = 2 + picture_input.count("-i")
            audio_input, audio_graph = mix_graph(
                plan.audio, audio_tracks, first_audio, final_samples
            )
            audio_stream = "[audiomix]"
        filter_options = (
            ["-filter_complex_threads", "1"] if graph or audio_graph else []
        )
        # A picture format change may reinitialize FFmpeg's video filters. Keep
        # the audio graph separate so the audio sample clock and sidechain survive.
        for filters in (graph, audio_graph):
            if filters:
                filter_options += ["-filter_complex", ";".join(filters)]
        if control:
            control.check(work)
            control.check_memory()
        report("Encoding final MP4", 90)
        total_us = _round(plan.segments[-1].end_frame * 1_000_000 / plan.rate)

        def final_progress(time_us: int) -> None:
            report("Encoding final MP4", 90 + min(9, round(9 * time_us / total_us)))

        _run(
            executable,
            [
                "-protocol_whitelist",
                "file",
                "-f",
                "concat",
                "-safe",
                "1",
                "-threads",
                _threads(),
                "-i",
                str(concat),
                "-f",
                "s16le",
                "-ar",
                str(AUDIO_RATE),
                "-ac",
                "2",
                "-i",
                str(work / "audio.pcm"),
                *picture_input,
                *audio_input,
                *filter_options,
                "-map",
                picture_stream,
                "-map",
                audio_stream,
                *video_options,
                "-c:a",
                "aac",
                "-video_track_timescale",
                str(plan.rate.numerator),
                "-movflags",
                "+faststart",
                str(result),
            ],
            deadline,
            cwd=work,
            watch=work,
            on_time=final_progress if control else None,
        )
        if control:
            control.check(work)
        if output.exists() or output.is_symlink():
            raise RenderFailed("The export destination is already in use.")
        result.rename(output)

import logging
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import BinaryIO
from uuid import UUID

from reelio_core.cut import clip_duration, clip_end, ordered_clips, validate_no_overlaps
from reelio_core.errors import InvalidEdit, UnsupportedExport
from reelio_core.models import MediaAsset, Project, Resolution

logger = logging.getLogger(__name__)
AUDIO_RATE = 48_000
MAX_DURATION_US = 2 * 60 * 60 * 1_000_000


class RenderFailed(Exception):
    pass


@dataclass(frozen=True)
class Segment:
    start_frame: int
    end_frame: int
    asset: MediaAsset | None = None
    source_start_us: int = 0
    source_duration_us: int = 0

    @property
    def frames(self) -> int:
        return self.end_frame - self.start_frame


@dataclass(frozen=True)
class RenderPlan:
    resolution: Resolution
    rate: Fraction
    segments: tuple[Segment, ...]


def _round(value: Fraction) -> int:
    return (2 * value.numerator + value.denominator) // (2 * value.denominator)


def _seconds(microseconds: int) -> str:
    return f"{microseconds // 1_000_000}.{microseconds % 1_000_000:06d}"


def build_plan(project: Project) -> RenderPlan:
    tracks = project.timeline.tracks
    if not tracks or not tracks[0].clips:
        raise UnsupportedExport(
            "Add video clips to the primary track before exporting."
        )
    if any(track.clips for track in tracks[1:]):
        raise UnsupportedExport("Export supports clips on the primary track only.")
    try:
        validate_no_overlaps(project.timeline)
    except InvalidEdit as error:
        raise UnsupportedExport(str(error)) from error

    resolution = project.settings.resolution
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
    clips = ordered_clips(tracks[0])
    if len(clips) > 200 or clip_end(clips[-1]) > MAX_DURATION_US:
        raise UnsupportedExport(
            "Export supports up to 200 clips and two hours of timeline duration."
        )

    assets = {asset.id: asset for asset in project.assets}
    segments = []
    cursor = 0
    for clip in clips:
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
            Segment(start, end, asset, clip.source_start_us, clip_duration(clip))
        )
        cursor = end
    return RenderPlan(resolution, rate, tuple(segments))


def _run(
    executable: str,
    arguments: list[str],
    deadline: float,
    source: BinaryIO | None = None,
) -> None:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise RenderFailed("The export timed out.")
    try:
        result = subprocess.run(
            [
                executable,
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-xerror",
                "-n",
                *arguments,
            ],
            stdin=source if source is not None else subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            check=False,
            timeout=remaining,
        )
    except (FileNotFoundError, PermissionError) as error:
        raise RenderFailed(
            "Install FFmpeg with libx264 and AAC support and make it available on PATH."
        ) from error
    except subprocess.TimeoutExpired as error:
        raise RenderFailed("The export timed out.") from error
    except OSError as error:
        raise RenderFailed("FFmpeg could not be started.") from error
    if result.returncode:
        if (
            b"Unknown encoder" in result.stderr
            or b"Protocol not found" in result.stderr
        ):
            raise RenderFailed("FFmpeg must support the fd protocol, libx264, and AAC.")
        logger.warning(
            "FFmpeg export error: %s", result.stderr[-2000:].decode(errors="replace")
        )
        raise RenderFailed(
            "FFmpeg could not render the timeline. A source file may be corrupt or unsupported."
        )


def _render_segment(
    plan: RenderPlan,
    segment: Segment,
    video: Path,
    audio: Path,
    media_path: Callable[[UUID], Path],
    executable: str,
    deadline: float,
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
            "2",
            "-i",
            "fd:",
        ]
    audio_stream = "0:a:0"
    if segment.asset is None or not segment.asset.has_audio:
        args += ["-f", "lavfi", "-i", f"anullsrc=r={AUDIO_RATE}:cl=stereo"]
        audio_stream = "1:a:0"
    samples = _round(segment.end_frame * AUDIO_RATE / plan.rate) - _round(
        segment.start_frame * AUDIO_RATE / plan.rate
    )
    source_duration = _seconds(segment.source_duration_us)
    video_trim = f"trim=end={source_duration}," if segment.asset is not None else ""
    audio_trim = (
        f"atrim=end={source_duration},"
        if segment.asset and segment.asset.has_audio
        else ""
    )
    video_filters = (
        f"{video_trim}fps=fps={rate}:start_time=0:eof_action=pass,scale={width}:{height}:force_original_aspect_ratio=decrease:"
        f"force_divisible_by=2,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,"
        f"tpad=stop_mode=clone:stop={segment.frames},trim=end_frame={segment.frames}"
    )
    audio_filters = f"aresample={AUDIO_RATE}:async=1:first_pts=0,{audio_trim}apad,atrim=end_sample={samples}"
    args += [
        "-map",
        "0:V:0",
        "-map_metadata",
        "-1",
        "-vf",
        video_filters,
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-preset",
        "veryfast",
        "-crf",
        "20",
        "-bf",
        "0",
        "-fps_mode",
        "passthrough",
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
        _run(executable, args, deadline)
    else:
        with media_path(segment.asset.id).open("rb") as source:
            _run(executable, args, deadline, source)
    if audio.stat().st_size != samples * 4:
        raise RenderFailed("FFmpeg returned an incomplete audio segment.")


def render_mp4(
    plan: RenderPlan,
    media_path: Callable[[UUID], Path],
    output: Path,
    executable: str = "ffmpeg",
) -> None:
    deadline = monotonic() + 20 * 60
    with TemporaryDirectory(prefix=".render-", dir=output.parent) as directory:
        work = Path(directory)
        manifest = ["ffconcat version 1.0"]
        with (work / "audio.pcm").open("xb") as audio:
            for index, segment in enumerate(plan.segments):
                video = work / f"segment-{index}.mp4"
                pcm = work / "segment.pcm"
                _render_segment(
                    plan, segment, video, pcm, media_path, executable, deadline
                )
                with pcm.open("rb") as samples:
                    shutil.copyfileobj(samples, audio)
                pcm.unlink()
                end = _round(segment.end_frame * 1_000_000 / plan.rate)
                start = _round(segment.start_frame * 1_000_000 / plan.rate)
                manifest += [f"file {video.name}", f"duration {_seconds(end - start)}"]
        concat = work / "segments.ffconcat"
        concat.write_text("\n".join(manifest) + "\n", encoding="ascii")
        result = work / "result.mp4"
        _run(
            executable,
            [
                "-protocol_whitelist",
                "file",
                "-f",
                "concat",
                "-safe",
                "1",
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
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-video_track_timescale",
                str(plan.rate.numerator),
                "-movflags",
                "+faststart",
                str(result),
            ],
            deadline,
        )
        if output.exists() or output.is_symlink():
            raise RenderFailed("The export destination is already in use.")
        result.rename(output)

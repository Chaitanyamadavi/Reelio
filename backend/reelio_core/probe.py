import json
import subprocess
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path

from .errors import InvalidMedia, ProbeUnavailable
from .models import MAX_TIMESTAMP_US, FrameRate, MediaAsset, Resolution

IMAGE_FORMATS = {"jpeg_pipe", "png_pipe", "webp_pipe", "bmp_pipe", "tiff_pipe"}
PROBE_FORMATS = IMAGE_FORMATS | {"mov", "matroska", "wav", "mp3", "flac", "ogg"}


def probe_media(path: Path, filename: str, executable: str = "ffprobe") -> MediaAsset:
    # Pass an open, seekable file as stdin. FFprobe cannot open paths or URLs with this whitelist.
    command = [
        executable,
        "-v",
        "error",
        "-protocol_whitelist",
        "fd",
        "-format_whitelist",
        ",".join(sorted(PROBE_FORMATS)),
        "-show_entries",
        "format=format_name,duration:"
        "stream=codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate,duration:"
        "stream_disposition=attached_pic",
        "-of",
        "json",
        "-i",
        "fd:",
    ]
    try:
        with path.open("rb") as source:
            result = subprocess.run(
                command, stdin=source, capture_output=True, timeout=20, check=False
            )
    except (FileNotFoundError, PermissionError) as error:
        raise ProbeUnavailable(
            "Install FFprobe 6.1 or newer and make it available on PATH."
        ) from error
    except subprocess.TimeoutExpired as error:
        raise InvalidMedia(
            "FFprobe timed out while reading this media file."
        ) from error
    except OSError as error:
        raise ProbeUnavailable("Unable to run FFprobe.") from error

    if result.returncode or result.stderr:
        if b"Protocol not found" in result.stderr:
            raise ProbeUnavailable(
                "FFprobe must support the fd protocol. Install FFprobe 6.1 or newer."
            )
        raise InvalidMedia("The file is invalid or uses an unsupported media format.")

    try:
        return _extract_metadata(json.loads(result.stdout), filename)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise InvalidMedia(
            "FFprobe could not read valid metadata from the file."
        ) from error


def _extract_metadata(probe: dict, filename: str) -> MediaAsset:
    container = probe["format"]
    streams = probe["streams"]
    audio = next(
        (stream for stream in streams if stream.get("codec_type") == "audio"), None
    )
    video = next(
        (
            stream
            for stream in streams
            if stream.get("codec_type") == "video"
            and not stream.get("disposition", {}).get("attached_pic")
        ),
        None,
    )
    is_image = container["format_name"] in IMAGE_FORMATS
    if video is None and (audio is None or is_image):
        raise InvalidMedia("The file has no supported video, audio, or image stream.")

    resolution = None
    rate = None
    if video is not None:
        resolution = Resolution(width=video["width"], height=video["height"])
        if not is_image:
            rate = _frame_rate(video.get("avg_frame_rate")) or _frame_rate(
                video.get("r_frame_rate")
            )

    duration = None
    if not is_image:
        duration = _duration_us(container.get("duration"))
        if duration is None:
            durations = (
                _duration_us(stream.get("duration"))
                for stream in (video, audio)
                if stream
            )
            duration = max(
                (value for value in durations if value is not None), default=None
            )

    return MediaAsset(
        filename=filename,
        kind="image" if is_image else "video" if video is not None else "audio",
        duration_us=duration,
        resolution=resolution,
        frame_rate=rate,
        video_codec=video.get("codec_name") if video else None,
        audio_codec=audio.get("codec_name") if audio else None,
        has_audio=audio is not None,
    )


def _duration_us(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        duration = Decimal(value)
    except InvalidOperation:
        return None
    if not duration.is_finite() or not 0 < duration <= MAX_TIMESTAMP_US:
        return None
    microseconds = int((duration * 1_000_000).to_integral_value(rounding=ROUND_HALF_UP))
    return microseconds if 0 < microseconds <= MAX_TIMESTAMP_US else None


def _frame_rate(value: str | None) -> FrameRate | None:
    if not value or len(value) > 30:
        return None
    try:
        rate = Fraction(value)
        return FrameRate(numerator=rate.numerator, denominator=rate.denominator)
    except (ValueError, ZeroDivisionError):
        return None

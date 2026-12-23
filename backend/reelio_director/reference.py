import json
import math
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from statistics import mean, median
from struct import iter_unpack
from tempfile import TemporaryDirectory, TemporaryFile
from time import monotonic

from reelio_core.audio_models import Enhancement
from reelio_core.errors import InvalidEdit
from reelio_core.models import Resolution
from reelio_render.analysis import RATE, analyze_pcm
from reelio_render.control import RenderControl, render_control
from reelio_render.errors import RenderFailed
from reelio_render.ffmpeg import _run, _seconds
from reelio_render.visual_analysis import decode_frames, summarize

from .models import (
    Compatibility,
    Finding,
    Frame,
    Profile,
    Reference,
    ReferenceMetrics,
    Report,
)

SAMPLE_RATES = {"eco": 3, "balanced": 4, "performance": 6}
REFERENCE_NOTES = (
    "Shot durations and cut counts are estimates from sampled abrupt picture changes.",
    "The median shot duration excludes shots cut off by the analysis window.",
    "Balanced and Performance estimate camera movement and zoom when OpenCV is available. Subject motion can influence these estimates.",
    "Audio loudness is sampled RMS and peak in dBFS. Beat candidates are inferred from transients.",
    "Dialogue coverage and speech density require an attached timed transcript.",
    "Music separation, OCR, font identification and transition reconstruction are unavailable.",
)


def _fraction(value):
    return round(max(0.0, min(1.0, value)), 4)


def _db(value):
    return round(20 * math.log10(max(value, 1e-6)), 2)


def _audio(path, work, ffmpeg, start, length, *, has_audio):
    if not has_audio:
        return None
    dest = work / "audio.pcm"
    with path.open("rb") as source:
        _run(
            ffmpeg,
            [
                "-threads",
                "1",
                "-filter_threads",
                "1",
                "-ss",
                _seconds(start),
                "-protocol_whitelist",
                "fd",
                "-format_whitelist",
                "mov,matroska,ogg,wav,flac,mp3",
                "-i",
                "fd:",
                "-map",
                "0:a:0",
                "-vn",
                "-t",
                _seconds(length),
                "-ar",
                str(RATE),
                "-ac",
                "1",
                "-f",
                "s16le",
                str(dest),
            ],
            monotonic() + 90,
            source,
            watch=work,
        )
    count = total = peak = clipped = silent_samples = 0
    with dest.open("rb") as stream:
        while data := stream.read(16_000):
            if control := render_control.get():
                control.check()
            samples = [value for (value,) in iter_unpack("<h", data)]
            total += sum(value * value for value in samples)
            count += len(samples)
            peak = max(peak, *map(abs, samples))
            clipped += sum(abs(value) >= 32760 for value in samples)
            silent_samples += sum(abs(value) <= 384 for value in samples)
    if not count:
        return None
    return (
        dest,
        _db(math.sqrt(total / count) / 32768),
        _db(peak / 32768),
        clipped,
        silent_samples / count,
    )


def _picture(
    path, work, request, duration, ffmpeg, width, height, control, observe=None
):
    fps = SAMPLE_RATES[request.mode]
    total = max(1, math.ceil(duration * fps / 1_000_000))
    decoded = work / "reference.rgb"
    decode_frames(
        path,
        decoded,
        width,
        height,
        fps,
        request.start_us,
        total,
        monotonic() + 120,
        ffmpeg,
    )
    frame_size = width * height * 3
    count = 0
    palette = Counter()
    contrasts = (
        summarize(decoded, width * height).contrast if decoded.stat().st_size else 0
    )
    saturations, motion, shifts = [], [], []
    cuts, zooms = [], []
    prev = prev_gray = None
    cv2 = None
    if request.mode != "eco":
        try:
            import cv2
            import numpy as np

            cv2.setNumThreads(1)
        except ImportError:
            cv2 = None
    with decoded.open("rb") as stream:
        while len(frame := stream.read(frame_size)) == frame_size:
            control.check()
            if observe:
                observe(frame, width, height)
            sample = frame[0::12], frame[1::12], frame[2::12]
            chroma = 0
            for red, green, blue in zip(*sample, strict=True):
                high = max(red, green, blue)
                chroma += (high - min(red, green, blue)) / max(1, high)
                palette[(red // 32, green // 32, blue // 32)] += 1
            saturations.append(chroma / max(1, len(sample[0])))
            # Reuse the palette sample across all three channels. A stride
            # of three bytes in rgb24 would compare only the red channel.
            picture = b"".join(sample)
            if prev is not None:
                difference = sum(
                    abs(a - b) for a, b in zip(prev, picture, strict=True)
                ) / (len(picture) * 255)
                time_us = request.start_us + round(count * 1_000_000 / fps)
                if difference >= 0.29:
                    cuts.append(time_us)
                else:
                    motion.append(difference)
                    if cv2 is not None and prev_gray is not None:
                        gray = np.frombuffer(frame, dtype=np.uint8).reshape(
                            height, width, 3
                        )
                        shifts, zooms = _optical_pair(
                            cv2, np, prev_gray, gray, shifts, zooms, time_us
                        )
            if cv2 is not None:
                prev_gray = np.frombuffer(frame, dtype=np.uint8).reshape(
                    height, width, 3
                )
            prev = picture
            count += 1
    if not count:
        raise RenderFailed("The reference contains no decodable sample frames.")
    return count, cuts, contrasts, saturations, motion, shifts, zooms, palette, fps


def _optical_pair(cv2, np, previous, current, shifts, zooms, time_us):
    old, new = (
        cv2.cvtColor(previous, cv2.COLOR_RGB2GRAY),
        cv2.cvtColor(current, cv2.COLOR_RGB2GRAY),
    )
    features = cv2.goodFeaturesToTrack(
        old, maxCorners=36, qualityLevel=0.03, minDistance=5
    )
    if features is None or len(features) < 8:
        return shifts, zooms
    following, status, _ = cv2.calcOpticalFlowPyrLK(old, new, features, None)
    if following is None or status is None:
        return shifts, zooms
    selected = status.reshape(-1).astype(bool)
    if selected.sum() < 8:
        return shifts, zooms
    matrix, inliers = cv2.estimateAffinePartial2D(
        features[selected],
        following[selected],
        method=cv2.RANSAC,
        ransacReprojThreshold=2.0,
    )
    if matrix is not None and inliers is not None and float(np.mean(inliers)) >= 0.6:
        width = current.shape[1]
        shifts.append(
            min(1, math.hypot(float(matrix[0, 2]), float(matrix[1, 2])) / width * 8)
        )
        scale = math.hypot(float(matrix[0, 0]), float(matrix[0, 1]))
        if (
            0.88 <= scale <= 1.12
            and abs(scale - 1) >= 0.018
            and (not zooms or time_us - zooms[-1] > 700_000)
        ):
            zooms.append(time_us)
    return shifts, zooms


def _median_complete_shot(shots):
    return round(median(shots[1:-1])) if len(shots) >= 4 else None


def analyze_reference(
    asset,
    path,
    request,
    transcript,
    control: RenderControl,
    ffmpeg,
    report,
    *,
    observe=None,
):
    if (
        asset.kind != "video"
        or not asset.duration_us
        or not asset.resolution
        or request.start_us >= asset.duration_us
    ):
        raise InvalidEdit(
            "Choose a timed video reference and a sample start within the recording."
        )
    length = min(request.sample_us, asset.duration_us - request.start_us)
    width = 128
    height = max(
        36, min(180, round(width * asset.resolution.height / asset.resolution.width))
    )
    ratio = math.gcd(asset.resolution.width, asset.resolution.height)
    with TemporaryDirectory(prefix="reelio-style-") as directory:
        work = Path(directory)
        report("Sampling reference picture")
        count, cuts, contrast, saturation, motion, shifts, zooms, palette, fps = (
            _picture(
                path,
                work,
                request,
                length,
                ffmpeg,
                width,
                height,
                control,
                observe,
            )
        )
        length = min(length, round(count * 1_000_000 / fps))
        end = request.start_us + length
        cuts = [value for value in cuts if value < end]
        bounds = [request.start_us, *cuts, end]
        shots = tuple(right - left for left, right in zip(bounds, bounds[1:]))
        report("Measuring reference audio")
        audio = _audio(
            path, work, ffmpeg, request.start_us, length, has_audio=asset.has_audio
        )
        rms = peak = silence = activity = beat_matches = None
        beat_candidates = 0
        if audio:
            pcm, rms, peak, _, _ = audio
            audio_analysis = analyze_pcm(pcm)
            audio_duration = max(1, audio_analysis.duration_us)
            silence = _fraction(
                sum(item.end_us - item.start_us for item in audio_analysis.silence)
                / audio_duration
            )
            activity = _fraction(
                sum(item.end_us - item.start_us for item in audio_analysis.activity)
                / audio_duration
            )
            beats = tuple(value + request.start_us for value in audio_analysis.beats_us)
            beat_candidates = len(beats)
            if beats:
                beat_matches = sum(
                    any(
                        abs(beat - cut) <= max(100_000, 500_000 / fps) for beat in beats
                    )
                    for cut in cuts
                )
        speech = None
        density = None
        if transcript:
            covered = words = 0
            previous = request.start_us
            for cue in transcript.segments:
                left, right = max(cue.start_us, request.start_us), min(cue.end_us, end)
                if left >= right:
                    continue
                covered += max(0, right - max(previous, left))
                previous = max(previous, right)
                words += (
                    sum(left <= word.start_us < right for word in cue.words)
                    if cue.words
                    else round(
                        len(cue.text.split())
                        * (right - left)
                        / (cue.end_us - cue.start_us)
                    )
                )
            speech = _fraction(covered / max(1, length))
            density = round(words * 60_000_000 / max(1, length), 1)
        return ReferenceMetrics(
            aspect=f"{asset.resolution.width // ratio}:{asset.resolution.height // ratio}",
            duration_us=asset.duration_us,
            sampled_us=length,
            cadence_fps=fps,
            frames=count,
            cuts=tuple(cuts),
            shots_us=shots,
            average_shot_us=round(mean(shots)),
            median_shot_us=_median_complete_shot(shots),
            cuts_per_minute=round(len(cuts) * 60_000_000 / max(1, length), 2),
            movement=_fraction((mean(motion) if motion else 0) * 4),
            camera_shift=_fraction(mean(shifts)) if shifts else None,
            zoom_events=len(zooms) if shifts else None,
            colours=tuple(
                "#" + "".join(f"{channel * 32 + 16:02X}" for channel in values)
                for values, _ in palette.most_common(6)
            ),
            contrast=_fraction(contrast),
            saturation=_fraction(mean(saturation)),
            audio_rms_dbfs=rms,
            audio_peak_dbfs=peak,
            silence=silence,
            audio_activity=activity,
            words_per_minute=density,
            dialogue=speech,
            beat_cut_matches=beat_matches,
            sampled_beat_candidates=beat_candidates,
        )


def reference_profile(project_id, reference: Reference, name: str) -> Profile:
    if reference.status != "succeeded" or reference.metrics is None:
        raise InvalidEdit(
            "Wait for a completed reference analysis before deriving a style."
        )
    return profile_from_metrics(reference.metrics, name).model_copy(
        update={"reference_id": reference.id, "reference_project_id": project_id}
    )


def profile_from_metrics(metrics: ReferenceMetrics, name: str) -> Profile:
    """Derive style estimates independently of project storage."""
    typical_shot = metrics.median_shot_us or _median_complete_shot(metrics.shots_us)
    speech_rate = metrics.words_per_minute
    caption_density = None
    if (
        speech_rate is not None
        and metrics.sampled_us >= 6_000_000
        and (metrics.dialogue or 0) >= 0.30
        and speech_rate * metrics.sampled_us >= 12 * 60_000_000
    ):
        if speech_rate >= 165:
            caption_density = "dense"
        elif speech_rate < 110:
            caption_density = "sparse"
        else:
            caption_density = "balanced"
    return Profile(
        name=name,
        average_shot_us=max(
            500_000, min(900_000_000, typical_shot or metrics.average_shot_us)
        ),
        caption_density=caption_density,
        cut_aggressiveness=_fraction(metrics.cuts_per_minute / 36),
        palette=metrics.colours,
        contrast=round(max(-0.35, min(0.35, (metrics.contrast - 0.5) * 0.6)), 3),
        saturation=round(max(-0.3, min(0.3, (metrics.saturation - 0.45) * 0.55)), 3),
        camera=_fraction(metrics.camera_shift or 0),
        motion=_fraction(metrics.movement * 0.6),
        zoom_per_minute=min(120, metrics.zoom_events * 60_000_000 / metrics.sampled_us)
        if metrics.zoom_events is not None
        else None,
        audio=Enhancement(normalize=metrics.audio_rms_dbfs is not None),
        target_rms_dbfs=max(-65, min(0, metrics.audio_rms_dbfs))
        if metrics.audio_rms_dbfs is not None
        else None,
        transitions="cuts" if metrics.cuts else "unobserved",
        provenance="reference",
        confidence={
            "pacing": 0.68 if typical_shot else 0.45 if metrics.cuts else 0.35,
            "camera": 0.52 if metrics.camera_shift is not None else 0,
            "palette": 0.77,
            "audio": 0.82 if metrics.audio_rms_dbfs is not None else 0,
            "speech": 0.7 if metrics.dialogue is not None else 0,
            "transitions": 0.32,
        },
        notes="Derived from sampled appearance and timing. Transcript pace can suggest caption grouping. Layout, typography and transition choices remain editable.",
    )


def compatibility(profile: Profile) -> Compatibility:
    supported = [
        "Cut preferences inform suggested source windows. Explicit required and excluded ranges constrain cuts.",
        "Manual caption positioning and typography map to Typography styles.",
        "Contrast and saturation map to Visual grade controls.",
        "Manual layout, opening and closing preferences map to Scene templates.",
        "Normalization, dialogue enhancement and explicit music ducking use Audio controls.",
        "Shot duration and pacing inform Intelligent Clipping settings and style.",
    ]
    if profile.caption_density:
        supported.append(
            "A saved caption density can guide grouping when building captions from timed words."
        )
    approximated = [
        "Reference palette and contrast describe sampled pixels rather than reconstructed grading settings.",
        "Camera and motion intensities map to restrained existing presets.",
        "Reference audio RMS is advisory. Enabled normalization uses the existing Audio Engine treatment.",
        "Transitions are represented by supported edits, with no reconstruction of transition shapes.",
    ]
    unsupported = [
        "Reference fonts, caption placement, on-screen text density and animation curves are not inferred.",
        "Rendered reference assets, logos, creator graphics and music are not copied.",
        "Music separation, creator workflow reconstruction and exact reference matching are unavailable.",
    ]
    return Compatibility(
        supported=tuple(supported),
        approximated=tuple(approximated),
        unsupported=tuple(unsupported),
    )


def _probe(path, ffprobe, control):
    with (
        TemporaryFile() as log,
        path.open("rb") as source,
        subprocess.Popen(
            [
                ffprobe,
                "-protocol_whitelist",
                "fd",
                "-format_whitelist",
                "mov",
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                "fd:",
            ],
            stdin=source,
            stdout=log,
            stderr=subprocess.DEVNULL,
        ) as process,
    ):
        start = monotonic()
        try:
            while process.poll() is None:
                control.check()
                if monotonic() - start > 20:
                    raise RenderFailed(
                        "Could not inspect the export within the probe deadline."
                    )
                try:
                    process.wait(timeout=0.15)
                except subprocess.TimeoutExpired:
                    pass
            if process.returncode:
                raise RenderFailed("FFprobe could not read the completed export.")
            log.seek(0)
            return json.load(log)
        finally:
            if process.poll() is None:
                process.kill()


def inspect_render(path, record, frame_dir, control: RenderControl, ffmpeg, ffprobe):
    start = monotonic()
    probe = _probe(path, ffprobe, control)
    video = next(
        (item for item in probe["streams"] if item["codec_type"] == "video"), None
    )
    audio = next(
        (item for item in probe["streams"] if item["codec_type"] == "audio"), None
    )
    if not video:
        raise RenderFailed("The export has no video stream.")
    duration = round(float(video.get("duration", probe["format"]["duration"])) * 1e6)
    rate = video["avg_frame_rate"]
    resolution = Resolution(width=video["width"], height=video["height"])
    frames = int(video["nb_frames"]) if video.get("nb_frames", "").isdigit() else None
    findings = list(record.findings)
    expected = record.expected
    target = expected.resolution
    if target and (not record.preview and resolution != target):
        findings.append(
            Finding(
                level="error",
                check="resolution",
                message="Rendered dimensions differ from the requested output.",
            )
        )
    if frames is None:
        findings.append(
            Finding(
                level="info",
                check="frame_count",
                message="The MP4 provides no reliable frame count.",
            )
        )
    from fractions import Fraction

    nominal = Fraction(expected.frame_rate.numerator, expected.frame_rate.denominator)
    if record.expected_duration_us is not None and abs(
        duration - record.expected_duration_us
    ) > max(40_000, 1e6 / nominal):
        findings.append(
            Finding(
                level="error",
                check="duration",
                message="Encoded duration differs from the planned timeline by more than one frame.",
            )
        )
    if Fraction(rate) != nominal:
        findings.append(
            Finding(
                level="warning",
                check="frame_rate",
                message="Observed frame rate differs from the requested clock.",
            )
        )
    if frames is not None and abs(frames / Fraction(rate) - duration / 1e6) > max(
        0.04, 1 / nominal
    ):
        findings.append(
            Finding(
                level="warning",
                check="frame_count",
                message="Frame count differs from the measured stream duration.",
            )
        )
    if not audio:
        findings.append(
            Finding(
                level="warning",
                check="audio_stream",
                message="The output contains no audio stream.",
            )
        )
    audio_duration = (
        round(float(audio["duration"]) * 1e6)
        if audio and audio.get("duration")
        else None
    )
    offset = (
        round(
            (float(audio.get("start_time", 0)) - float(video.get("start_time", 0)))
            * 1e6
        )
        if audio
        else None
    )
    if audio_duration is not None and (
        abs(audio_duration - duration) > 60_000 or abs(offset or 0) > 40_000
    ):
        findings.append(
            Finding(
                level="warning",
                check="stream_alignment",
                message="Audio and video start or end at different container timestamps.",
            )
        )
    with TemporaryDirectory(prefix=".quality-", dir=frame_dir.parent) as directory:
        work = Path(directory)
        frame_limit = 96
        measured_us = min(duration, 120_000_000)
        target_rate = min(4, max(0.05, frame_limit * 1e6 / max(1, measured_us)))
        sampled = work / "preview.rgb"
        decode_frames(
            path,
            sampled,
            64,
            36,
            f"{target_rate:.6f}",
            0,
            frame_limit,
            monotonic() + 90,
            ffmpeg,
        )
        frame_size = 64 * 36 * 3
        count = black = 0
        palette = Counter()
        with sampled.open("rb") as stream:
            while len(frame := stream.read(frame_size)) == frame_size:
                if round(count / target_rate * 1e6) >= measured_us:
                    break
                if max(frame) <= 28 or sum(frame) / frame_size < 8:
                    black += 1
                palette.update(
                    (frame[i] // 32, frame[i + 1] // 32, frame[i + 2] // 32)
                    for i in range(0, len(frame), 12)
                )
                count += 1
        data = _audio(path, work, ffmpeg, 0, measured_us, has_audio=bool(audio))
        peak = data[2] if data else None
        clipped = data[3] if data else 0
        quiet = None
        if data:
            audio_summary = analyze_pcm(data[0])
            quiet = _fraction(
                sum(span.end_us - span.start_us for span in audio_summary.silence)
                / max(1, audio_summary.duration_us)
            )
        if black:
            findings.append(
                Finding(
                    level="warning",
                    check="black_frames",
                    message=f"{black} of {count} samples were near black. Review whether those frames are intentional.",
                )
            )
        if clipped:
            findings.append(
                Finding(
                    level="warning",
                    check="audio_clipping",
                    message=f"{clipped} sampled PCM values reached near full scale.",
                )
            )
        if quiet is not None and quiet > 0.5:
            findings.append(
                Finding(
                    level="warning",
                    check="silence",
                    message=f"{quiet:.0%} of sampled audio met the silence threshold. Review the intended audio.",
                )
            )
        if measured_us < duration:
            findings.append(
                Finding(
                    level="info",
                    check="sample_window",
                    message="Audio and black-frame checks cover the first 120 seconds.",
                )
            )
        points = tuple(
            Frame(index=index, time_us=round(duration * proportion))
            for index, proportion in enumerate((0.12, 0.42, 0.72, 0.92))
        )
        for point in points:
            control.check(work)
            with path.open("rb") as source:
                _run(
                    ffmpeg,
                    [
                        "-ss",
                        _seconds(point.time_us),
                        "-protocol_whitelist",
                        "fd",
                        "-format_whitelist",
                        "mov",
                        "-i",
                        "fd:",
                        "-map",
                        "0:V:0",
                        "-an",
                        "-vf",
                        "scale=320:320:force_original_aspect_ratio=decrease:force_divisible_by=2",
                        "-frames:v",
                        "1",
                        "-threads",
                        "1",
                        "-update",
                        "1",
                        str(work / f"{point.index}.jpg"),
                    ],
                    monotonic() + 20,
                    source,
                )
        points = tuple(
            point for point in points if (work / f"{point.index}.jpg").is_file()
        )
        frame_dir.mkdir(exist_ok=True)
        for point in points:
            shutil.move(work / f"{point.index}.jpg", frame_dir / f"{point.index}.jpg")
    return Report(
        id=record.id,
        revision=record.revision,
        resolution=resolution,
        frame_rate=rate,
        frames=frames,
        duration_us=duration,
        audio_duration_us=audio_duration,
        audio_offset_us=offset,
        audio_peak_dbfs=peak,
        audio_rms_dbfs=data[1] if data else None,
        colours=tuple(
            "#" + "".join(f"{channel * 32 + 16:02X}" for channel in values)
            for values, _ in palette.most_common(6)
        ),
        clipped_samples=clipped,
        silence_fraction=quiet,
        sampled_frames=count,
        black_frames=black,
        findings=tuple(findings),
        frames_available=points,
        wall_s=round(monotonic() - start, 3),
    )

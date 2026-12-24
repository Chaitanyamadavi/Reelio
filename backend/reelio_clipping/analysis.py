import json
import logging
import multiprocessing
import re
from bisect import bisect_left
from collections.abc import Iterable
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from time import monotonic, time_ns
from uuid import UUID, uuid4

from pydantic import TypeAdapter, ValidationError

from reelio_core.errors import EditConflict, InvalidEdit, ProjectError
from reelio_core.models import MediaAsset, TimedText
from reelio_core.probe import PROBE_FORMATS
from reelio_core.resources import heavy_work, log_job_result
from reelio_core.store import ProjectStore, media_fingerprint
from reelio_render.analysis import analyze_pcm
from reelio_render.control import RenderCancelled, RenderControl, render_control
from reelio_render.errors import RenderFailed
from reelio_render.ffmpeg import _run, _seconds
from reelio_transcribe.worker import load_model, transcribe_audio

from .models import (
    AnalysisRequest,
    AnalysisStatus,
    ChatInput,
    Segment,
    Signal,
    TranscriptInput,
)
from .repository import Repository
from .voice import VOICE_VERSION, voice_samples

CHUNK_US = 60_000_000
BIN_US = 1_000_000
MAX_ANALYSIS_US = 12 * 60 * 60 * 1_000_000
FILLER = frozenset({"um", "uh", "erm"})
TOKEN = re.compile(r"[^\W_]+(?:['’][^\W_]+)?", re.UNICODE)
ANSWER = re.compile(r"^(yes|no|because|the reason|it depends|we|i)\b", re.IGNORECASE)
SIGNALS = TypeAdapter(tuple[Signal, ...])
logger = logging.getLogger(__name__)


def terms(text: str) -> set[str]:
    return {token.casefold() for token in TOKEN.findall(text) if len(token) > 2}


def assets_for(
    store: ProjectStore, project_id: UUID, request: AnalysisRequest
) -> tuple[MediaAsset, ...]:
    available = {asset.id: asset for asset in store.load(project_id).assets}
    assets = tuple(available.get(identifier) for identifier in request.asset_ids)
    if any(
        asset is None or asset.kind == "image" or not asset.duration_us
        for asset in assets
    ):
        raise InvalidEdit("Select imported audio or video with a known duration.")
    if sum(asset.duration_us for asset in assets) > MAX_ANALYSIS_US:
        raise InvalidEdit(
            "Analyze up to twelve hours per job. Split longer sessions into separate jobs."
        )
    return assets


def fingerprint(store, project_id, assets):
    return {
        str(asset.id): media_fingerprint(store.media_path(project_id, asset.id))
        for asset in assets
    }


def store_input(repo: Repository, asset: MediaAsset, body: TranscriptInput | ChatInput):
    if not asset.duration_us or asset.kind == "image":
        raise InvalidEdit("Choose a recording with a known duration.")
    if isinstance(body, TranscriptInput):
        kind = "transcript"
        if any(cue.end_us > asset.duration_us for cue in body.cues):
            raise InvalidEdit("Transcript cues must fit within the recording.")
        if any(a.start_us > b.start_us for a, b in zip(body.cues, body.cues[1:])):
            raise InvalidEdit("Transcript cues must be ordered by start time.")
    else:
        kind = "chat"
        if any(event.time_us >= asset.duration_us for event in body.events):
            raise InvalidEdit("Chat timestamps must fit within the recording.")
    with repo.connect(write=True) as db:
        db.execute(
            "INSERT INTO inputs VALUES (?, ?, ?) ON CONFLICT(asset,kind) DO UPDATE SET value=excluded.value",
            (str(asset.id), kind, body.model_dump_json()),
        )


def sentence_cues(cue: TimedText) -> Iterable[TimedText]:
    text = cue.text
    # Keep punctuation inside a timed cue when word timing is unavailable.
    if not cue.words:
        yield cue
        return
    offsets = []
    cursor = 0
    for word in cue.words:
        index = text.find(word.text, cursor)
        cursor = index + len(word.text)
        offsets.append(index)
    boundaries = [
        0,
        *(match.end() for match in re.finditer(r"[.!?][”\"']?\s+(?=[A-Z0-9])", text)),
        len(text),
    ]
    if len(boundaries) <= 2:
        yield cue
        return
    cuts = list(zip(boundaries, boundaries[1:]))
    groups = []
    for start, end in cuts:
        left, right = bisect_left(offsets, start), bisect_left(offsets, end)
        words = cue.words[left:right]
        if not words:
            yield cue
            return
        groups.append(
            TimedText(
                text=text[start:end],
                start_us=words[0].start_us,
                end_us=max(word.end_us for word in words),
                words=words,
            )
        )
    yield from groups


def structure(
    asset: UUID, cues: Iterable[TimedText], previous: Segment | None = None
) -> Iterable[Segment]:
    paragraph = previous.paragraph if previous else 0
    for cue in cues:
        for sentence in sentence_cues(cue):
            gap = max(0, sentence.start_us - previous.cue.end_us) if previous else 0
            old, new = (
                (terms(previous.cue.text), terms(sentence.text))
                if previous
                else (set(), set())
            )
            topic = bool(
                gap >= 1_200_000
                or (
                    gap >= 650_000 and len(old) >= 4 and len(new) >= 4 and not old & new
                )
            )
            if previous and (topic or gap >= 800_000):
                paragraph += 1
            question = sentence.text.rstrip('”"').endswith("?")
            annotated = Segment(
                asset_id=asset,
                cue=sentence,
                question=question,
                pause_before_us=gap,
                answer_likely=bool(
                    previous
                    and previous.question
                    and gap < 2_500_000
                    and ANSWER.match(sentence.text)
                ),
                topic_boundary=topic,
                paragraph=paragraph,
                fillers=tuple(
                    word.start_us
                    for word in sentence.words
                    if word.text.casefold().strip(".,!?") in FILLER
                ),
            )
            yield annotated
            previous = annotated


def supported_speech(cues: tuple[TimedText, ...]) -> Iterable[TimedText]:
    """Ignore isolated short ASR guesses over music, silence or effects."""
    for index, cue in enumerate(cues):
        if len(cue.text) <= 12 and len(TOKEN.findall(cue.text)) <= 1:
            near_previous = (
                index > 0 and cue.start_us - cues[index - 1].end_us < 2_500_000
            )
            near_next = (
                index + 1 < len(cues)
                and cues[index + 1].start_us - cue.end_us < 2_500_000
            )
            if not (near_previous or near_next):
                continue
        yield cue


def _shift(cue: TimedText, shift: int) -> TimedText:
    return TimedText(
        text=cue.text,
        start_us=cue.start_us + shift,
        end_us=cue.end_us + shift,
        words=tuple(
            word.model_copy(
                update={
                    "start_us": word.start_us + shift,
                    "end_us": word.end_us + shift,
                }
            )
            for word in cue.words
        ),
    )


def _worker(connection, cache, options):
    try:
        model = load_model(cache, options)
        connection.send(("ready", None))
        language = options.language
        language_asset = None
        while True:
            path, length, asset = connection.recv()
            if asset != language_asset:
                language = options.language
                language_asset = asset
            cues, language = transcribe_audio(model, path, length, language)
            connection.send(
                ("ok", [cue.model_dump(mode="json", exclude={"id"}) for cue in cues])
            )
    except EOFError:
        return
    except RuntimeError as error:
        connection.send(("error", str(error)))
    except Exception:
        logger.exception("Clipping speech worker failed")
        connection.send(
            (
                "error",
                "Speech recognition failed. Check the selected local model and device.",
            )
        )
    finally:
        connection.close()


class SpeechWorker:
    def __init__(self, cache, options, control):
        self.cache = cache
        self.options = options
        self.control = control
        self.process = None
        self.pipe = None

    def _receive(self, timeout: int):
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            self.control.check()
            if self.pipe.poll(0.2):
                try:
                    status, data = self.pipe.recv()
                except EOFError as error:
                    raise RenderFailed("The local speech worker stopped.") from error
                if status == "error":
                    raise RenderFailed(data)
                return data
            if not self.process.is_alive():
                raise RenderFailed("The local speech worker stopped.")
        raise RenderFailed("The local speech worker exceeded its chunk deadline.")

    def transcribe(self, path, length, asset):
        if self.process is None:
            context = multiprocessing.get_context("spawn")
            self.pipe, child = context.Pipe()
            self.process = context.Process(
                target=_worker, args=(child, self.cache, self.options), daemon=True
            )
            try:
                self.process.start()
            finally:
                child.close()
            self._receive(480)
        try:
            self.control.check()
            self.pipe.send((path, length, asset))
            return tuple(TimedText.model_validate(item) for item in self._receive(240))
        except (RenderFailed, OSError):
            # The caller owns the chunk directory and may remove it on return.
            self.close(force=True)
            raise

    def close(self, *, force=False):
        pipe, process = self.pipe, self.process
        self.pipe = self.process = None
        if pipe:
            pipe.close()
        if process and process.pid is not None:
            if not force:
                process.join(timeout=0.5)
            if process.is_alive():
                process.terminate()
            process.join(timeout=2)
            if process.is_alive():
                process.kill()
                process.join()
            process.close()


def extract(ffmpeg, path, start, length, args, target):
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
                ",".join(sorted(PROBE_FORMATS)),
                "-i",
                "fd:",
                "-t",
                _seconds(length),
                *args,
                str(target),
            ],
            monotonic() + 120,
            source,
            watch=target.parent,
        )


PICTURE_VERSION = 4


def _speaker(frames, cascade, voiced):
    gray = frames[len(frames) // 2]
    height, width = gray.shape
    boxes = cascade.detectMultiScale(
        gray, scaleFactor=1.12, minNeighbors=4, minSize=(14, 14)
    )
    if not len(boxes) or (len(boxes) > 1 and not voiced):
        return None

    def mouth_motion(box):
        x, y, w, h = map(int, box)
        mouth = frames[:, y + 3 * h // 5 : y + 9 * h // 10, x + w // 4 : x + 3 * w // 4]
        return mouth.std(axis=0).mean()

    x, y, w, h = max(boxes, key=mouth_motion)
    return ((x + w / 2) / width, (y + h / 2) / height)


def _detail(before, frames, after):
    """Measure lasting changes and local movement, discount global light and pan."""
    import numpy as np

    # Inspect quarter frames only in bins with a visible change. Comparing
    # shoulders avoids rewarding a single white flash or a camera bounce.
    a, b = before.astype(float), after.astype(float)
    delta = b - a
    residual = np.abs(delta - np.median(delta))
    changed = residual > 24
    fraction = float(changed.mean())
    if fraction < 0.018:
        return 0.0, 0.0, 0.18
    # Test small camera translations on a sparse grid.
    if a.std() > 10:
        reference = b[3:-3:3, 3:-3:3]
        error = np.abs(reference - a[3:-3:3, 3:-3:3]).mean()
        for dx, dy in (
            (1, 0),
            (-1, 0),
            (0, 1),
            (0, -1),
            (2, 0),
            (-2, 0),
            (0, 2),
            (0, -2),
            (1, 1),
            (-1, -1),
            (1, -1),
            (-1, 1),
        ):
            shifted = a[3 + dy : dy - 3 : 3, 3 + dx : dx - 3 : 3]
            if np.abs(reference - shifted).mean() < error * 0.48:
                return 0.0, 0.0, 0.12
    # A textured new composition that holds, including a stylized hard cut.
    contrast = min(1.0, float(b.std()) / 40)
    settled = np.abs(frames[-1].astype(float) - b).mean()
    reveal = min(1.0, fraction * 6) * contrast * max(0.0, 1 - settled / 12)
    h, w = changed.shape
    central = changed[h // 5 : 4 * h // 5, w // 4 : 3 * w // 4].mean()
    # Local changes near the subject are useful even on a held background.
    expression = min(1.0, max(0.0, float(central - fraction)) * 4) * contrast
    return reveal, expression, 1.0


def _picture(ffmpeg, asset, path, work, start, end, mode, detector, voice=None):
    if asset.kind != "video":
        return {}
    width, height = {"eco": (96, 54), "balanced": (144, 80), "performance": (192, 108)}[
        mode
    ]
    sampled = work / "frames.gray"
    lead = min(start, BIN_US)
    tail = min(asset.duration_us - end, BIN_US)
    extract(
        ffmpeg,
        path,
        start - lead,
        end - start + lead + tail,
        [
            "-map",
            "0:V:0",
            "-an",
            "-vf",
            f"fps=8:round=up,scale={width}:{height}:flags=area,format=gray",
            "-pix_fmt",
            "gray",
            "-f",
            "rawvideo",
            "-threads",
            "1",
        ],
        sampled,
    )
    import numpy as np

    # Decode once. Keep one compact record per second, refining active bins
    # with quarter-second motion and an 8x8 difference hash for replay detection.
    previous = None
    picture = {}
    if sampled.stat().st_size:
        samples = np.memmap(sampled, dtype=np.uint8, mode="r").reshape(
            -1, height, width
        )
        if lead:
            previous = samples[min(4, len(samples) - 1)]
        for offset in range(start, end, BIN_US):
            index = (offset - start + lead) * 8 // BIN_US
            dense = samples[index : index + 8]
            frames = dense[::2]
            if not len(frames):
                break
            gray = frames[len(frames) // 2]
            difference = (
                float(np.abs(gray.astype(np.int16) - previous).mean() / 255)
                if previous is not None
                else 0
            )
            before = samples[max(index - 1, 0)]
            after = samples[min(index + 8, len(samples) - 1)]
            reveal = expression = 0.0
            stability = 1.0
            if (
                difference > 0.008
                or np.abs(dense[-1].astype(np.int16) - before).mean() > 2
            ):
                reveal, expression, stability = _detail(before, dense, after)
            previous = gray
            motion = min(1.0, difference * 3)
            cuts = int(difference > 0.22)
            action_x = action_y = None
            signature = ""
            if len(frames) > 1 and (
                motion > 0.04
                or np.abs(frames[-1].astype(np.int16) - frames[0]).mean() > 3
            ):
                # Resolve fast motion inside promising bins on the eighth-second
                # grid. Two interleaved passes keep the same 250 ms baseline.
                changes = np.abs(dense[2:].astype(np.int16) - dense[:-2])
                deltas = changes.mean(axis=(1, 2)) / 255
                weights = np.maximum(changes.mean(axis=0) - 12, 0)
                if weights.sum() and not cuts:
                    action_x = float(
                        np.average(
                            (np.arange(width) + 0.5) / width,
                            weights=weights.sum(axis=0),
                        )
                    )
                    action_y = float(
                        np.average(
                            (np.arange(height) + 0.5) / height,
                            weights=weights.sum(axis=1),
                        )
                    )
                motion = max(motion, min(1.0, float(np.median(deltas)) * 4))
                if motion > 0.055 and gray.std() > 12:
                    grid = (
                        gray[: height // 8 * 8, : width // 9 * 9]
                        .reshape(8, height // 8, 9, width // 9)
                        .mean(axis=(1, 3))
                    )
                    signature = np.packbits(grid[:, 1:] > grid[:, :-1]).tobytes().hex()
            face = (
                _speaker(frames, detector[1], (offset - start) in (voice or {}))
                if detector
                else None
            )
            picture[offset] = (
                motion if cuts else motion * stability,
                cuts,
                face,
                signature,
                action_x,
                action_y,
                reveal,
                expression,
            )
    return picture


def _count(values, left, right):
    return bisect_left(values, right) - bisect_left(values, left)


def _signals(ffmpeg, asset, path, work, start, end, mode, detector):
    audio = None
    voice = {}
    impacts = {}
    if asset.has_audio:
        pcm = work / "summary.pcm"
        extract(
            ffmpeg,
            path,
            start,
            end - start,
            [
                "-map",
                "0:a:0",
                "-vn",
                "-af",
                "aresample=8000:async=1:first_pts=0",
                "-ar",
                "8000",
                "-ac",
                "1",
                "-f",
                "s16le",
            ],
            pcm,
        )
        if pcm.stat().st_size:
            audio = analyze_pcm(pcm)
            voice = voice_samples(pcm, impacts)
    picture = _picture(ffmpeg, asset, path, work, start, end, mode, detector, voice)
    items = []
    for position in range(start, end, BIN_US):
        stop = min(end, position + BIN_US)
        left, right = position - start, stop - start
        motion, cuts, face, signature, action_x, action_y, reveal, expression = (
            picture.get(position, (0, 0, None, "", None, None, 0, 0))
        )
        properties = {}
        if audio:
            active = sum(
                max(0, min(right, interval.end_us) - max(left, interval.start_us))
                for interval in audio.activity
            )
            bucket = min(
                len(audio.waveform) - 1,
                left * len(audio.waveform) // max(1, audio.duration_us),
            )
            properties = dict(
                activity=min(1.0, active / (right - left)),
                voice=voice.get(left),
                audio=audio.waveform[bucket] / 255,
                peaks=_count(audio.peaks_us, left, right),
                transients=_count(audio.transients_us, left, right),
            )
        items.append(
            Signal(
                start_us=position,
                end_us=stop,
                visual=motion,
                reveal=reveal,
                expression=expression,
                impact=impacts.get(left, 0),
                signature=signature,
                action_x=action_x,
                action_y=action_y,
                cuts=cuts,
                faces=int(face is not None),
                face_x=face[0] if face else None,
                face_y=face[1] if face else None,
                **properties,
            )
        )
    silence = [
        (start + item.start_us, start + item.end_us)
        for item in (audio.silence if audio else ())
    ]
    return items, silence


def _face_detector():
    try:
        import cv2
        import numpy as np
    except ImportError as error:
        raise RenderFailed(
            "Install the optional camera extra to sample face presence."
        ) from error
    cv2.setNumThreads(1)
    model = cv2.CascadeClassifier(
        cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    )
    if model.empty():
        raise RenderFailed("The optional OpenCV face classifier is unavailable.")
    return np, model


def track_canvas(project, timeline, store, ffmpeg="ffmpeg"):
    """Use the same bounded and cached observations as automated shorts."""
    windows = {}
    for track in timeline.tracks:
        for clip in track.clips:
            frame = clip.framing or (
                timeline.canvas.framing if timeline.canvas else None
            )
            if frame and frame.mode == "smart" and not clip.subject_path:
                windows.setdefault(clip.asset_id, []).append(
                    (clip.source_start_us, clip.source_end_us)
                )
    if not windows:
        return timeline
    from reelio_clipping.analysis import camera_samples
    from reelio_clipping.production import Style, smart_paths

    repo = Repository(store, project.id)
    for asset in project.assets:
        if asset.id in windows and asset.kind == "video":
            signals = camera_samples(
                store,
                repo,
                asset,
                Style(name="Smart Crop", camera="auto"),
                ffmpeg,
                windows=windows[asset.id],
            )
            timeline = smart_paths(timeline, signals, asset.id)
    return timeline


def camera_samples(
    store, repo, asset, style, ffmpeg, *, joins=False, recipe=None, windows=None
):
    """Sample for tracking and shot joins, including audio for dialogue-aware edits."""
    if recipe and not (
        recipe.speed != "off"
        or recipe.shake
        or recipe.sound_effects
        or recipe.shot_interval_ms
        or recipe.transitions != "off"
        or recipe.beat_sync
        or recipe.zoom > 1
    ):
        if recipe.tracking != "template":
            style = style.model_copy(update={"camera": recipe.tracking})
        recipe = None
    if (
        not recipe
        and style.camera not in {"auto", "face", "action"}
        and not (joins and style.transitions)
    ):
        return ()
    path = store.media_path(repo.project_id, asset.id)
    identity = media_fingerprint(path)
    detector = None
    if style.camera in {"auto", "face"} or (
        recipe and recipe.tracking in ("auto", "face")
    ):
        try:
            detector = _face_detector()
        except RenderFailed:
            pass  # The camera compiler can follow motion or fall back to center.
    picture = asset if recipe else asset.model_copy(update={"has_audio": False})
    samples = []
    control = render_control.get()
    for start in range(0, asset.duration_us, CHUNK_US):
        if control:
            control.check()
        end = min(asset.duration_us, start + CHUNK_US)
        if windows is not None and not any(
            left < end and right > start for left, right in windows
        ):
            continue
        key = f"camera:{bool(detector)}:{picture.has_audio}:{start}"
        version = f"{PICTURE_VERSION}:{identity}"
        cached = repo.input(asset.id, key)
        if cached:
            previous, data = json.loads(cached)
            if previous == version:
                samples.extend(SIGNALS.validate_json(data))
                continue
        with heavy_work, TemporaryDirectory() as folder:
            try:
                items, _ = _signals(
                    ffmpeg, picture, path, Path(folder), start, end, "eco", detector
                )
            except RenderCancelled:
                raise
            except RenderFailed as error:
                raise InvalidEdit(
                    "Could not read video for camera tracking."
                ) from error
        if control:
            control.check()
        with repo.connect(write=True) as db:
            db.execute(
                "INSERT OR REPLACE INTO inputs(asset,kind,value) VALUES (?,?,?)",
                (
                    str(asset.id),
                    key,
                    json.dumps((version, SIGNALS.dump_json(tuple(items)).decode())),
                ),
            )
        samples.extend(items)
    return samples


def compile_summary(rows):
    counts = dict(
        analyzed_us=0,
        chunks=0,
        audio_activity_us=0,
        audio_peaks=0,
        transients=0,
        scene_change_samples=0,
        face_samples=0,
    )
    weight = 0
    for start, end, signals in rows:
        counts["chunks"] += 1
        counts["analyzed_us"] += end - start
        for signal in SIGNALS.validate_json(signals):
            duration = signal.end_us - signal.start_us
            counts["audio_activity_us"] += round(duration * signal.activity)
            counts["audio_peaks"] += signal.peaks
            counts["transients"] += signal.transients
            counts["scene_change_samples"] += signal.cuts
            counts["face_samples"] += signal.faces
            weight += signal.visual * duration
    return {
        **counts,
        "visual_activity_mean": min(1.0, weight / max(1, counts["analyzed_us"])),
    }


def _reuse_samples(db, status, asset, fingerprints, transcript):
    """Seed a new Shorts analysis without touching a manual job's candidates."""
    source = str(asset.id)
    target = str(status.id)
    samples_job = text_job = None
    identity = json.loads(fingerprints)[source]
    for row in db.execute(
        "SELECT id, fingerprints, status FROM analysis WHERE id != ? ORDER BY sequence DESC",
        (target,),
    ):
        if json.loads(row["fingerprints"]).get(source) != identity:
            continue
        saved = AnalysisStatus.model_validate_json(row["status"])
        if saved.status != "succeeded":
            continue
        if (
            samples_job is None
            and saved.voice_version == VOICE_VERSION
            and saved.picture_version == PICTURE_VERSION
            and (not status.sampled_faces or saved.sampled_faces)
        ):
            samples_job = row["id"]
        # An older job may still have the only transcript on this machine.
        if (
            not transcript
            and text_job is None
            and not saved.speech_unavailable
            and db.execute(
                "SELECT 1 FROM transcript WHERE job=? AND asset=? LIMIT 1",
                (row["id"], source),
            ).fetchone()
        ):
            text_job = row["id"]
        if samples_job and (transcript or text_job):
            break
    if not samples_job and not text_job:
        return status
    if text_job:
        db.execute(
            "INSERT INTO transcript SELECT ?,asset,start,end,cue,search FROM transcript WHERE job=? AND asset=?",
            (target, text_job, source),
        )
    count = 0
    if samples_job:
        count = db.execute(
            "INSERT INTO chunk SELECT ?,asset,start,end,signals,silence,? FROM chunk WHERE job=? AND asset=?",
            (target, int(bool(text_job)), samples_job, source),
        ).rowcount
    status = status.model_copy(
        update={
            "reused_chunks": count,
            "reused_transcript": bool(text_job),
            "completed_chunks": count if text_job else 0,
        }
    )
    db.execute(
        "UPDATE analysis SET status=? WHERE id=?", (status.model_dump_json(), target)
    )
    return status


class AnalysisJobs:
    def __init__(self, ffmpeg: str, cache: Path):
        self.ffmpeg = ffmpeg
        self.cache = cache
        self.lock = Lock()
        self.owner = str(uuid4())
        self.active = None

    def start(
        self,
        store,
        project_id,
        request,
        resume: UUID | None = None,
        *,
        transcript: TranscriptInput | None = None,
        reuse_samples: bool = False,
    ):
        repo = Repository(store, project_id)
        assets = assets_for(store, project_id, request)
        current_fingerprint = json.dumps(
            fingerprint(store, project_id, assets), sort_keys=True
        )
        identifier = resume or request.request_id or uuid4()
        with self.lock, repo.connect(write=True) as db:
            found = db.execute(
                "SELECT * FROM analysis WHERE id = ?", (str(identifier),)
            ).fetchone()
            if found:
                status = AnalysisStatus.model_validate_json(found["status"])
                if (
                    found["request"] != request.model_dump_json()
                    or found["fingerprints"] != current_fingerprint
                ):
                    raise EditConflict(
                        "Analysis settings or source media changed. Start a new analysis."
                    )
                if (
                    resume is None
                    or status.status == "succeeded"
                    or (self.active and self.active[0] == identifier)
                ):
                    return self._effective(status, identifier)
            if not found and request.speech == "provided":
                count = db.execute(
                    "SELECT count(*) FROM inputs WHERE kind='transcript' AND asset IN ("
                    + ",".join("?" for _ in assets)
                    + ")",
                    tuple(str(asset.id) for asset in assets),
                ).fetchone()[0]
                if count != len(assets):
                    raise InvalidEdit(
                        "Attach a timed transcript to every recording in this analysis."
                    )
            if self.active or not heavy_work.acquire(blocking=False):
                raise EditConflict(
                    "Reelio is processing media. Retry when the active job finishes."
                )
            try:
                if found:
                    status = status.model_copy(
                        update={
                            "status": "queued",
                            "stage": "Resuming saved chunks",
                            "error": None,
                            "reused_chunks": status.completed_chunks,
                        }
                    )
                    db.execute(
                        "UPDATE analysis SET status = ?, owner = ? WHERE id = ?",
                        (status.model_dump_json(), self.owner, str(identifier)),
                    )
                else:
                    lengths = [asset.duration_us for asset in assets]
                    status = AnalysisStatus(
                        id=identifier,
                        project_id=project_id,
                        duration_us=sum(lengths),
                        voice_version=VOICE_VERSION,
                        picture_version=PICTURE_VERSION,
                        sampled_faces=request.faces,
                        total_chunks=sum(
                            (size + CHUNK_US - 1) // CHUNK_US for size in lengths
                        ),
                    )
                    db.execute(
                        "INSERT INTO analysis VALUES (?, ?, ?, ?, ?, ?)",
                        (
                            str(identifier),
                            time_ns(),
                            request.model_dump_json(),
                            status.model_dump_json(),
                            current_fingerprint,
                            self.owner,
                        ),
                    )
                    db.executemany(
                        "INSERT INTO analysis_input SELECT ?, asset, kind, value FROM inputs WHERE asset=? AND kind NOT LIKE 'camera:%'",
                        [(str(identifier), str(asset.id)) for asset in assets],
                    )
                    if transcript:
                        db.execute(
                            "INSERT OR REPLACE INTO analysis_input VALUES (?,?,?,?)",
                            (
                                str(identifier),
                                str(transcript.asset_id),
                                "transcript",
                                transcript.model_dump_json(),
                            ),
                        )
                    if reuse_samples and len(assets) == 1:
                        status = _reuse_samples(
                            db, status, assets[0], current_fingerprint, transcript
                        )
                db.commit()
                event = Event()
                worker = Thread(
                    target=self._work,
                    args=(store, repo, status, request, assets, event),
                    daemon=True,
                )
                self.active = identifier, project_id, event, worker
                worker.start()
            except Exception:
                self.active = None
                heavy_work.release()
                raise
        return status

    def _effective(self, status, identifier):
        if status.status in {"queued", "running"} and (
            not self.active or self.active[:2] != (identifier, status.project_id)
        ):
            return status.model_copy(
                update={"status": "interrupted", "stage": "Resume saved analysis"}
            )
        return status

    def status(self, repo, identifier):
        with self.lock:
            return self._effective(repo.status(identifier), identifier)

    def cancel(self, repo, identifier):
        with self.lock:
            if self.active and self.active[:2] == (identifier, repo.project_id):
                self.active[2].set()
            return self._effective(repo.status(identifier), identifier)

    def shutdown(self):
        with self.lock:
            active = self.active
            if active:
                active[2].set()
        if active:
            active[3].join(timeout=12)

    def _work(self, store, repo, job, request, assets, event):
        control = RenderControl(request.mode, event)
        token = render_control.set(control)
        start = monotonic()
        speech = SpeechWorker(self.cache, request.transcription, control)
        try:
            detector = None
            if request.faces:
                detector = _face_detector()
            done = 0
            repo.update(job.id, status="running")
            for asset in assets:
                done = self._asset(
                    store, repo, job, request, asset, speech, detector, done, control
                )
            control.check()
            final = {
                "status": "succeeded",
                "stage": "Ready to generate candidates",
                "progress": 100,
            }
        except RenderCancelled:
            final = {"status": "cancelled", "stage": "Resume saved analysis"}
        except (RenderFailed, ProjectError, ValidationError) as error:
            final = {
                "status": "failed",
                "stage": "Analysis paused",
                "error": str(error)[:400],
            }
        except Exception:
            logger.exception("Clipping analysis failed")
            final = {
                "status": "failed",
                "stage": "Analysis paused",
                "error": "Could not process or save this recording.",
            }
        finally:
            try:
                speech.close()
                if event.is_set():
                    final = {
                        "status": "cancelled",
                        "stage": "Resume saved analysis",
                        "error": None,
                    }
                render_control.reset(token)
                with self.lock:
                    repo.update(
                        job.id,
                        elapsed_s=round(job.elapsed_s + monotonic() - start, 3),
                        **final,
                    )
                    self.active = None
                    heavy_work.release()
                log_job_result(
                    "clipping-analysis", job.id, final["status"], monotonic() - start
                )
            except Exception:
                logger.exception("Clipping analysis cleanup failed")
                with self.lock:
                    self.active = None
                    heavy_work.release()

    def _asset(self, store, repo, job, request, asset, speech, detector, done, control):
        path = store.media_path(repo.project_id, asset.id)
        saved = json.loads(repo.analysis(job.id)["fingerprints"])
        raw = (
            repo.input(asset.id, "transcript", job.id)
            if request.speech != "none"
            else None
        )
        imported = TranscriptInput.model_validate_json(raw).cues if raw else ()
        recognize = (
            request.speech in {"local", "auto"}
            and asset.has_audio
            and not job.speech_unavailable
            and not job.reused_transcript
        )
        cue_starts = [cue.start_us for cue in imported]
        previous = None
        with repo.connect() as db:
            indexed = {
                row["start"]: bool(row["speech_done"])
                for row in db.execute(
                    "SELECT start, speech_done FROM chunk WHERE job = ? AND asset = ?",
                    (str(job.id), str(asset.id)),
                )
            }
        for start in range(0, asset.duration_us, CHUNK_US):
            control.check()
            if tuple(saved[str(asset.id)]) != media_fingerprint(path):
                raise EditConflict("Source media changed. Start a new analysis.")
            end = min(start + CHUNK_US, asset.duration_us)
            if indexed.get(start):
                done += 1
                continue
            with TemporaryDirectory(
                prefix=".analysis-", dir=repo.input_path()
            ) as directory:
                work = Path(directory)
                control.check(work)
                try:
                    control.check_memory()
                except RenderFailed:
                    # Optional recognition can hold most of the available RAM
                    # between chunks. Keep prior cues and finish the signal pass.
                    if request.speech != "auto" or not speech.process:
                        raise
                    speech.close(force=True)
                    recognize = False
                    repo.update(job.id, speech_unavailable=True)
                    control.check_memory()
                if start not in indexed:
                    repo.update(job.id, stage="Sampling audio and picture")
                    signals, silence = _signals(
                        self.ffmpeg,
                        asset,
                        path,
                        work,
                        start,
                        end,
                        request.mode,
                        detector,
                    )
                    with repo.connect(write=True) as db:
                        db.execute(
                            "INSERT INTO chunk VALUES (?,?,?,?,?,?,0)",
                            (
                                str(job.id),
                                str(asset.id),
                                start,
                                end,
                                SIGNALS.dump_json(tuple(signals)),
                                json.dumps(silence),
                            ),
                        )
                cues = ()
                if raw:
                    cues = imported[
                        bisect_left(cue_starts, start) : bisect_left(cue_starts, end)
                    ]
                elif recognize:
                    repo.update(job.id, stage="Transcribing current chunk")
                    before = monotonic()
                    try:
                        wav = work / "speech.wav"
                        extract(
                            self.ffmpeg,
                            path,
                            start,
                            end - start,
                            [
                                "-map",
                                "0:a:0",
                                "-vn",
                                "-af",
                                "aresample=16000:async=1:first_pts=0",
                                "-ar",
                                "16000",
                                "-ac",
                                "1",
                                "-c:a",
                                "pcm_s16le",
                            ],
                            wav,
                        )
                        recognized = speech.transcribe(wav, end - start, asset.id)
                        if request.speech == "auto":
                            recognized = supported_speech(recognized)
                        cues = tuple(_shift(cue, start) for cue in recognized)
                    except RenderCancelled:
                        raise
                    except (RenderFailed, OSError, ValidationError):
                        if request.speech != "auto":
                            raise
                        speech.close(force=True)
                        recognize = False
                        repo.update(job.id, speech_unavailable=True)
                    duration = (
                        repo.status(job.id).transcription_s + monotonic() - before
                    )
                    repo.update(job.id, transcription_s=round(duration, 3))
                control.check()
                with repo.connect(write=True) as db:
                    prior = db.execute(
                        "SELECT cue FROM transcript WHERE job=? AND asset=? AND start<? ORDER BY start DESC LIMIT 1",
                        (str(job.id), str(asset.id), start),
                    ).fetchone()
                    previous = Segment.model_validate_json(prior[0]) if prior else None
                    rows = [
                        (
                            str(job.id),
                            str(asset.id),
                            item.cue.start_us,
                            item.cue.end_us,
                            item.model_dump_json(),
                            item.cue.text.casefold(),
                        )
                        for item in structure(asset.id, cues, previous)
                    ]
                    db.executemany(
                        "INSERT OR IGNORE INTO transcript VALUES (?,?,?,?,?,?)", rows
                    )
                    db.execute(
                        "UPDATE chunk SET speech_done=1 WHERE job=? AND asset=? AND start=?",
                        (str(job.id), str(asset.id), start),
                    )
                    state = repo.status(job.id, db)
                    done += 1
                    state = state.model_copy(
                        update={
                            "completed_chunks": done,
                            "progress": min(99, done * 100 // job.total_chunks),
                        }
                    )
                    db.execute(
                        "UPDATE analysis SET status=? WHERE id=?",
                        (state.model_dump_json(), str(job.id)),
                    )
        return done

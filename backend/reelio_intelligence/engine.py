"""Bounded local scans and independently requested speech windows."""

import base64
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

import numpy as np

from reelio_clipping.analysis import SpeechWorker, _shift, extract
from reelio_clipping.voice import voice_samples
from reelio_core.errors import EditConflict, InvalidEdit
from reelio_core.store import media_fingerprint
from reelio_gateway.clip import ClipEncoder
from reelio_render.analysis import RATE, analyze_pcm
from reelio_render.control import RenderControl, render_control
from reelio_render.errors import RenderFailed
from reelio_render.visual_analysis import decode_frames
from reelio_transcribe.jobs import runtime_signature
from reelio_transcribe.models import TranscriptionOptions

from . import vision
from .models import ClipSpeech, Dialogue, Frame, Indexed, Moment, Search
from .ranking import embed, matches, ranked
from .repository import cached, database, fingerprint, save

SECOND = 1_000_000
CHUNK = 16 * SECOND
FORMAT_VERSION = 2


def audio_seconds(path, ffmpeg, work, start, length):
    pcm = work / "summary.pcm"
    extract(
        ffmpeg,
        path,
        start,
        length,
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
    if not pcm.stat().st_size:
        return {}
    analysis = analyze_pcm(pcm)
    impacts = {}
    voices = voice_samples(pcm, impacts)
    samples = np.fromfile(pcm, dtype="<i2").astype(float) / 32768
    seconds = {}
    for offset in range(0, length, SECOND):
        block = samples[offset // SECOND * RATE : (1 + offset // SECOND) * RATE]
        if not len(block):
            continue
        energy = round(10 * np.log10(max(1e-10, np.mean(block**2))), 2)
        end = min(length, offset + SECOND)
        silence = sum(
            max(0, min(end, span.end_us) - max(offset, span.start_us))
            for span in analysis.silence
        )
        voice = voices.get(offset)
        seconds[offset] = (
            float(energy),
            vision.unit(silence / (end - offset)),
            voice.voiced_ms if voice else 0,
            offset in impacts,
        )
    return seconds


class Scanner:
    def __init__(self, db, action):
        self.db = db
        self.face = vision.face_detector()
        if self.face:
            import cv2

            self.face_version = cv2.__version__
        else:
            self.face_version = None
        self.ocr = vision.ocr_program() if action.ocr else None
        self.encoder = ClipEncoder() if action.deep else None
        self.warnings = []
        if not self.face:
            self.warnings.append(
                "Install the camera extra to detect faces. Salient subjects remain available."
            )
        if action.ocr and not self.ocr:
            self.warnings.append(
                "Tesseract is unavailable. Install Tesseract with English data to index on-screen text."
            )
        self.ocr_version = (
            fingerprint(
                self.ocr,
                media_fingerprint(Path(self.ocr)),
                os.getenv("TESSDATA_PREFIX"),
            )
            if self.ocr
            else None
        )
        self.clip_version = self.encoder.version if self.encoder else None

    def features(self, image, digest):
        text = ""
        if self.ocr:
            key = fingerprint("ocr-v1", self.ocr_version, digest)
            value = cached(self.db, key)
            if value is None:
                try:
                    value = save(
                        self.db, key, vision.read_text(image, self.ocr).encode()
                    )
                except (subprocess.SubprocessError, OSError) as exc:
                    raise RenderFailed(
                        "OCR failed. Check Tesseract's English language data or disable OCR."
                    ) from exc
            text = value.decode()
        neural = None
        if self.encoder:
            key = fingerprint("clip-v1", self.clip_version, digest)
            value = cached(self.db, key)
            if value is None:
                value = save(self.db, key, self.encoder.image(image).encode())
            neural = value.decode()
        return text, neural

    def chunk(self, ctx, path, source, ffmpeg, work, start, length, shape, state):
        width, height = shape
        count = (length + vision.STEP - 1) // vision.STEP
        samples = work / "frames.rgb"
        decode_frames(
            path, samples, width, height, 4, start, count, monotonic() + 120, ffmpeg
        )
        audio = {}
        if source.has_audio:
            key = fingerprint(
                "audio", FORMAT_VERSION, source.sha256, ffmpeg, start, length
            )
            value = cached(self.db, key)
            if value is None:
                audio = audio_seconds(path, ffmpeg, work, start, length)
                save(self.db, key, json.dumps(audio).encode())
            else:
                audio = {int(k): v for k, v in json.loads(value).items()}
        frames = []
        previous = None
        if state.get("previous"):
            previous = np.frombuffer(
                base64.b64decode(state["previous"]), dtype=np.uint8
            ).reshape(32, 48, 3)
        with samples.open("rb") as stream:
            for i in range(count):
                ctx.check()
                raw = stream.read(width * height * 3)
                if len(raw) != width * height * 3:
                    break
                image = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 3)
                small = image[
                    np.linspace(0, height - 1, 32, dtype=int)[:, None],
                    np.linspace(0, width - 1, 48, dtype=int),
                ]
                timestamp = start + i * vision.STEP
                cut, motion, delta = vision.compare(small, previous)
                previous = small
                # Keep the one-second clock for audio, sample more densely near cuts and motion.
                if i % 4 and not cut and motion < 0.10 and not state.get("moving"):
                    continue
                events = []
                if cut:
                    state["scene"] += 1
                    events.append("cut")
                    motion = 0.0
                    delta.fill(0)
                moving = motion > 0.22
                if moving != state.get("moving", False):
                    events.append("motion-start" if moving else "motion-stop")
                state["moving"] = moving
                focus, box = vision.focus(small, delta)
                digest = vision.frame_key(image)
                faces = []
                if self.face:
                    key = fingerprint("faces", self.face_version, digest)
                    value = cached(self.db, key)
                    if value is None:
                        value = save(
                            self.db, key, json.dumps(self.face(image)).encode()
                        )
                    faces = json.loads(value)
                detections = [("face", b) for b in faces]
                if not faces and box:
                    detections.append(("subject", box))
                before = state["count"]
                subjects = vision.associate(
                    state, image, detections, timestamp, state["scene"]
                )
                if cut and any(s.track <= before for s in subjects):
                    events.append("return")
                if any(s.track > before for s in subjects):
                    events.append("subject-entry")
                text, neural = self.features(image, digest)
                if text and state.get("text") != text:
                    events.append("text-change")
                state["text"] = text
                shot = vision.classify(subjects, text, focus[2])
                energy, silence, voiced, impact = audio.get(
                    i // 4 * SECOND, (None, None, 0, False)
                )
                if i % 4 == 0:
                    if impact or (
                        energy is not None
                        and energy > -28
                        and energy - state.get("energy", energy) > 12
                    ):
                        events.append("impact")
                    if bool(voiced) != state.get("speaking", False):
                        events.append("speech-start" if voiced else "speech-stop")
                    if (silence or 0) > 0.7 and not state.get("quiet"):
                        events.append("silence-start")
                    state.update(
                        speaking=bool(voiced),
                        quiet=(silence or 0) > 0.7,
                        energy=energy if energy is not None else -100,
                    )
                tags = vision.color_names(small)
                tags.extend([shot, "motion" if moving else "still"])
                if faces:
                    tags.append("face")
                if text:
                    tags.append("text")
                if voiced:
                    tags.append("speech")
                if energy is None or silence and silence > 0.5:
                    tags.append("silence")
                elif energy > -18:
                    tags.append("loud")
                moment = Moment(
                    start_us=timestamp,
                    end_us=start + length,
                    scene=state["scene"],
                    shot=shot,
                    motion=motion,
                    saliency=focus,
                    subjects=tuple(subjects),
                    energy_dbfs=energy,
                    silence_fraction=silence,
                    voiced_ms=voiced,
                    text=text,
                    events=tuple(events),
                    concepts=tuple(tags),
                )
                if frames:
                    frames[-1]["moment"]["end_us"] = timestamp
                frames.append(
                    Frame(
                        moment=moment, embedding=embed(tags + events), neural=neural
                    ).model_dump(mode="json")
                )
        if not frames:
            raise RenderFailed("No frames decoded for this video interval.")
        state["previous"] = base64.b64encode(previous.tobytes()).decode("ascii")
        return {"state": state, "frames": frames}

    def scan(self, ctx, source, asset, path, ffmpeg, identity):
        action = ctx.task.action
        size = asset.resolution
        if not size:
            raise InvalidEdit("Index a video with known dimensions.")
        ratio = min(1.0, 384 / max(size.width, size.height))
        shape = (max(2, round(size.width * ratio)), max(2, round(size.height * ratio)))
        version = fingerprint(
            FORMAT_VERSION,
            source.sha256,
            source.duration_us,
            source.has_audio,
            shape,
            ffmpeg,
            self.face_version,
            self.ocr_version,
            self.clip_version,
        )
        keys = []
        state = {"count": 0, "scene": 1}
        hits = total = 0
        for start in range(0, source.duration_us, CHUNK):
            ctx.check()
            key = fingerprint("frames", version, start)
            keys.append(key)
            data = cached(self.db, key)
            if data is None:
                length = min(CHUNK, source.duration_us - start)
                with TemporaryDirectory(prefix="reelio-index-") as work:
                    chunk = self.chunk(
                        ctx,
                        path,
                        source,
                        ffmpeg,
                        Path(work),
                        start,
                        length,
                        shape,
                        state,
                    )
                if media_fingerprint(path) != identity:
                    raise EditConflict("The source changed while indexing.")
                save(self.db, key, json.dumps(chunk, separators=(",", ":")).encode())
            else:
                hits += 1
                chunk = json.loads(data)
            state = chunk["state"]
            total += len(chunk["frames"])
            ctx.report(
                f"Indexed {total} frames · {hits} cached chunks",
                min(95, round((start + CHUNK) * 95 / source.duration_us)),
            )
        manifest = dict(
            chunks=keys,
            chunk_us=CHUNK,
            profile=action.profile,
            duration=source.duration_us,
            clip=self.clip_version,
            warnings=self.warnings,
        )
        request = Search(limit=8)
        rows = matches(self.db, source.asset_id, source.sha256, manifest, request, None)
        highlights = ranked(rows, request)
        ctx.check()
        if media_fingerprint(path) != identity:
            raise EditConflict("The source changed while indexing.")
        self.db.execute(
            "INSERT OR REPLACE INTO catalog VALUES(?,?,?,?)",
            (
                str(source.asset_id),
                json.dumps(identity),
                source.sha256,
                json.dumps(manifest),
            ),
        )
        return Indexed(
            asset_id=source.asset_id,
            profile=action.profile,
            frames=total,
            scenes=state["scene"],
            tracks=state["count"],
            embedding="clip" if self.encoder else "concepts",
            warnings=tuple(self.warnings),
            highlights=highlights,
        ), hits == len(keys)


def transcribe(ctx, db, path, source, transcripts, control, identity):
    action = ctx.task.action
    if not source.has_audio or action.end_us > source.duration_us:
        raise InvalidEdit("Choose a range within a video containing audio.")
    options = TranscriptionOptions(model=action.model, language=action.language)
    key = fingerprint(
        "dialogue-v1",
        source.sha256,
        action.model_dump(),
        transcripts.ffmpeg,
        runtime_signature(transcripts.model_cache, options),
    )
    data = cached(db, key)
    if data is None:
        length = action.end_us - action.start_us
        ctx.report("Extracting selected audio only", 10)
        with TemporaryDirectory(prefix="reelio-dialogue-") as work:
            wav = Path(work) / "clip.wav"
            extract(
                transcripts.ffmpeg,
                path,
                action.start_us,
                length,
                [
                    "-map",
                    "0:a:0",
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "pcm_s16le",
                ],
                wav,
            )
            worker = SpeechWorker(transcripts.model_cache, options, control)
            try:
                ctx.report("Transcribing selected audio on this device", 35)
                cues = worker.transcribe(wav, length, source.asset_id)
            finally:
                worker.close()
        segments = tuple(_shift(c, action.start_us) for c in cues)
        result = Dialogue(
            asset_id=source.asset_id,
            start_us=action.start_us,
            end_us=action.end_us,
            segments=segments,
            words_per_minute=round(
                sum(len(s.text.split()) for s in segments) * 60 * SECOND / length, 1
            ),
            questions=sum("?" in s.text for s in segments),
        )
        if media_fingerprint(path) != identity:
            raise EditConflict("The source changed during transcription.")
        save(db, key, result.model_dump_json().encode())
    else:
        result = Dialogue.model_validate_json(data).model_copy(
            update={"asset_id": source.asset_id}
        )
    ctx.check()
    db.execute(
        "INSERT OR REPLACE INTO speech VALUES(?,?,?,?)",
        (source.sha256, action.start_us, action.end_us, key),
    )
    return result, data is not None


def execute(ctx, store, path, ffmpeg, transcripts):
    source = ctx.inputs[0]
    control = RenderControl("eco", ctx.stop)
    token = render_control.set(control)
    try:
        identity = media_fingerprint(path)
        with database(store, ctx.run.project_id) as db:
            if isinstance(ctx.task.action, ClipSpeech):
                return transcribe(ctx, db, path, source, transcripts, control, identity)
            asset = next(
                a
                for a in store.load(ctx.run.project_id).assets
                if a.id == source.asset_id
            )
            return Scanner(db, ctx.task.action).scan(
                ctx, source, asset, path, ffmpeg, identity
            )
    finally:
        render_control.reset(token)

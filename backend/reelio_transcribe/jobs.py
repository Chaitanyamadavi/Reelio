import hashlib
import logging
import subprocess
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from time import monotonic
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from pydantic import BaseModel, ConfigDict, ValidationError

from reelio_core.errors import EditConflict, InvalidEdit, ProjectError, StorageError
from reelio_core.models import MediaAsset
from reelio_core.probe import PROBE_FORMATS
from reelio_core.resources import heavy_work
from reelio_core.store import ProjectStore, write_document

from .models import Transcript, TranscriptionOptions

logger = logging.getLogger(__name__)
TIMEOUT_SECONDS = 30 * 60
MAX_DURATION_US = 2 * 60 * 60 * 1_000_000


class TranscriptionNotFound(ProjectError):
    pass


class TranscriptionFailed(Exception):
    pass


class TranscriptionStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    project_id: UUID
    asset_id: UUID
    status: Literal["queued", "running", "succeeded", "failed"] = "queued"
    stage: Literal["checking_cache", "extracting_audio", "transcribing"] | None = None
    transcript_id: UUID | None = None
    cached: bool = False
    error: str | None = None


def _run(
    executable: str,
    args: list[str],
    deadline: float,
    *,
    source=None,
    worker=False,
    cancelled: Event | None = None,
) -> None:
    try:
        with subprocess.Popen(
            [executable, *args],
            cwd=Path(__file__).resolve().parents[1],
            stdin=source if source is not None else subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        ) as process:
            try:
                while monotonic() < deadline and not (cancelled and cancelled.is_set()):
                    try:
                        _, stderr = process.communicate(timeout=0.25)
                        break
                    except subprocess.TimeoutExpired:
                        continue
                else:
                    raise TranscriptionFailed(
                        "Transcription stopped."
                        if cancelled and cancelled.is_set()
                        else "Transcription timed out."
                    )
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
            if process.returncode:
                if worker:
                    details = stderr.decode(errors="replace").strip().splitlines()
                    if details and details[-1].startswith(
                        (
                            "Install transcription support",
                            "This model is not cached",
                            "The model download failed",
                        )
                    ):
                        raise TranscriptionFailed(details[-1][:300])
                    raise TranscriptionFailed(
                        "Local transcription failed. Check the model cache and try Eco mode or a smaller model."
                    )
                raise TranscriptionFailed(
                    "FFmpeg could not extract audio from the source media."
                )
    except (FileNotFoundError, PermissionError) as error:
        raise TranscriptionFailed(
            "A required local executable is unavailable. Check Reelio diagnostics."
        ) from error


def runtime_signature(model_cache: Path, options: TranscriptionOptions) -> str:
    versions = []
    for name in ("faster-whisper", "ctranslate2"):
        try:
            versions.append(version(name))
        except PackageNotFoundError:
            versions.append("uninstalled")
    reference = (
        model_cache
        / f"models--Systran--faster-whisper-{options.model}"
        / "refs"
        / "main"
    )
    try:
        revision = (
            reference.read_text().strip()[:80] if reference.is_file() else "unknown"
        )
    except OSError:
        revision = "unknown"
    return ":".join((*versions, revision, options.device))


class TranscriptionJobs:
    def __init__(self, model_cache: Path, ffmpeg: str = "ffmpeg"):
        self.model_cache = model_cache.resolve()
        self.ffmpeg = ffmpeg
        self._jobs: dict[UUID, TranscriptionStatus] = {}
        self._active: UUID | None = None
        self._lock = Lock()
        self._worker: Thread | None = None
        self._cancel: Event | None = None

    def start(
        self,
        store: ProjectStore,
        project_id: UUID,
        asset_id: UUID,
        options: TranscriptionOptions,
    ) -> TranscriptionStatus:
        asset = next(
            (asset for asset in store.load(project_id).assets if asset.id == asset_id),
            None,
        )
        if asset is None:
            raise TranscriptionNotFound("Media asset not found in this project.")
        if (
            not asset.has_audio
            or asset.duration_us is None
            or asset.duration_us > MAX_DURATION_US
        ):
            raise InvalidEdit(
                "Transcription requires audio with a known duration of at most two hours."
            )
        with self._lock:
            if self._active is not None:
                raise EditConflict("A transcription job is already running.")
            if not heavy_work.acquire(blocking=False):
                raise EditConflict(
                    "Reelio is processing media. Try again when the current job finishes."
                )
            job = TranscriptionStatus(
                id=uuid4(), project_id=project_id, asset_id=asset_id
            )
            self._jobs[job.id] = job
            self._active = job.id
            if len(self._jobs) > 64:
                del self._jobs[next(iter(self._jobs))]
            try:
                self._cancel = Event()
                self._worker = Thread(
                    target=self._work,
                    args=(store, job, asset, options, self._cancel),
                    daemon=True,
                )
                self._worker.start()
            except RuntimeError as error:
                self._active = None
                del self._jobs[job.id]
                heavy_work.release()
                raise EditConflict(
                    "Could not start the transcription worker."
                ) from error
        return job

    def shutdown(self):
        with self._lock:
            worker = self._worker
            if self._cancel:
                self._cancel.set()
        if worker:
            worker.join(timeout=5)

    def cancel_job(self, project_id: UUID, job_id: UUID) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if (
                job
                and job.project_id == project_id
                and self._active == job_id
                and self._cancel
            ):
                self._cancel.set()

    def get(self, project_id: UUID, job_id: UUID | None = None) -> TranscriptionStatus:
        with self._lock:
            if job_id is None:
                for job in reversed(self._jobs.values()):
                    if job.project_id == project_id:
                        return job
            else:
                job = self._jobs.get(job_id)
                if job is not None and job.project_id == project_id:
                    return job
        raise TranscriptionNotFound("Transcription job not found.")

    @staticmethod
    def _transcript_path(
        store: ProjectStore, project_id: UUID, transcript_id: UUID
    ) -> Path:
        return store.transcripts_directory(project_id) / f"{transcript_id}.json"

    def load(
        self, store: ProjectStore, project_id: UUID, transcript_id: UUID
    ) -> Transcript:
        path = self._transcript_path(store, project_id, transcript_id)
        try:
            if path.is_symlink() or not path.is_file():
                raise TranscriptionNotFound("Transcript not found.")
            result = Transcript.model_validate_json(path.read_bytes())
            if result.id != transcript_id:
                raise StorageError("The transcript ID does not match its filename.")
            return result
        except (OSError, ValidationError) as error:
            raise StorageError("Could not read the saved transcript.") from error

    def edit_segment(
        self,
        store: ProjectStore,
        project_id: UUID,
        transcript_id: UUID,
        segment_id: UUID,
        revision: int,
        text: str,
    ) -> Transcript:
        with self._lock:
            current = self.load(store, project_id, transcript_id)
            if revision != current.revision:
                raise EditConflict("The transcript changed. Reload it before saving.")
            segments = list(current.segments)
            for index, segment in enumerate(segments):
                if segment.id != segment_id:
                    continue
                if text == segment.text:
                    return current
                try:
                    segments[index] = segment.__class__.model_validate(
                        {**dict(segment), "text": text, "words": ()}
                    )
                    updated = current.model_copy(
                        update={"segments": tuple(segments), "revision": revision + 1}
                    )
                    write_document(
                        updated, self._transcript_path(store, project_id, transcript_id)
                    )
                    return updated
                except ValidationError as error:
                    raise InvalidEdit(
                        error.errors()[0]["msg"].removeprefix("Value error, ")
                    ) from error
                except OSError as error:
                    raise StorageError(
                        "Could not save the transcript correction."
                    ) from error
        raise TranscriptionNotFound("Transcript segment not found.")

    def _update(self, job_id: UUID, **changes) -> None:
        with self._lock:
            self._jobs[job_id] = self._jobs[job_id].model_copy(update=changes)

    def _work(
        self,
        store: ProjectStore,
        job: TranscriptionStatus,
        asset: MediaAsset,
        options: TranscriptionOptions,
        cancelled: Event,
    ) -> None:
        try:
            self._update(job.id, status="running", stage="checking_cache")
            deadline = monotonic() + TIMEOUT_SECONDS
            directory = store.transcripts_directory(job.project_id)
            directory.mkdir(exist_ok=True)
            media = store.media_path(job.project_id, asset.id)
            digest = hashlib.sha256()
            with media.open("rb") as source:
                while chunk := source.read(1024 * 1024):
                    if cancelled.is_set():
                        raise TranscriptionFailed("Transcription stopped.")
                    if monotonic() >= deadline:
                        raise TranscriptionFailed("Transcription timed out.")
                    digest.update(chunk)
                key = uuid5(
                    NAMESPACE_URL,
                    f"reelio:asr:v2:{asset.id}:{digest.hexdigest()}:{options.model}:{options.language}:{runtime_signature(self.model_cache, options)}",
                )
                path = self._transcript_path(store, job.project_id, key)
                if path.is_symlink():
                    raise StorageError("The transcript cache entry is invalid.")
                if path.exists():
                    self.load(store, job.project_id, key)
                    self._update(
                        job.id, status="succeeded", transcript_id=key, cached=True
                    )
                    return
                self._update(job.id, stage="extracting_audio")
                source.seek(0)
                with TemporaryDirectory(prefix=".asr-", dir=directory) as folder:
                    self._transcribe(
                        Path(folder),
                        source,
                        key,
                        asset,
                        options,
                        job.id,
                        deadline,
                        path,
                        cancelled,
                    )
            self._update(job.id, status="succeeded", transcript_id=key)
        except (TranscriptionFailed, ProjectError) as error:
            self._update(job.id, status="failed", error=str(error))
        except Exception:
            logger.exception("Transcription failed")
            self._update(
                job.id,
                status="failed",
                error="Could not process or save the transcript.",
            )
        finally:
            with self._lock:
                if self._active == job.id:
                    self._active = None
                    self._worker = None
                    self._cancel = None
                    heavy_work.release()

    def _transcribe(
        self,
        folder,
        source,
        key,
        asset,
        options,
        job_id,
        deadline,
        destination,
        cancelled,
    ) -> None:
        audio, result = folder / "audio.wav", folder / "result.json"
        seconds, micros = divmod(asset.duration_us, 1_000_000)
        _run(
            self.ffmpeg,
            [
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-xerror",
                "-n",
                "-protocol_whitelist",
                "fd",
                "-format_whitelist",
                ",".join(sorted(PROBE_FORMATS)),
                "-i",
                "fd:",
                "-map",
                "0:a:0",
                "-vn",
                "-af",
                "aresample=16000:async=1:first_pts=0",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                "-t",
                f"{seconds}.{micros:06d}",
                str(audio),
            ],
            deadline,
            source=source,
            cancelled=cancelled,
        )
        self._update(job_id, stage="transcribing")
        options_args = ["--model", options.model, "--device", options.device]
        if options.language is not None:
            options_args += ["--language", options.language]
        if options.allow_download:
            options_args.append("--allow-download")
        _run(
            sys.executable,
            [
                "-m",
                "reelio_transcribe.worker",
                str(audio),
                str(result),
                str(self.model_cache),
                str(key),
                str(asset.id),
                str(asset.duration_us),
                *options_args,
            ],
            deadline,
            worker=True,
            cancelled=cancelled,
        )
        transcript = Transcript.model_validate_json(result.read_bytes())
        if transcript.id != key or transcript.asset_id != asset.id:
            raise StorageError("Transcription returned unexpected identifiers.")
        with self._lock:
            write_document(transcript, destination)

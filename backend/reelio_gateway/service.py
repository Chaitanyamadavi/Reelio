"""Choose from the exact destinations reviewed in the editor."""

import hashlib
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic, time
from uuid import UUID

from pydantic import ValidationError

from reelio_core.errors import EditConflict, ExportNotFound, InvalidEdit, ProjectError
from reelio_core.resources import available, heavy_work
from reelio_core.store import media_fingerprint
from reelio_director import agent

from .models import (
    CONTRACTS,
    MEDIA,
    Approval,
    Completion,
    Generated,
    Inference,
    Plan,
    Profile,
    Tokens,
    Usage,
)
from .providers import (
    Adapter,
    AgentClient,
    Binary,
    Call,
    Comfy,
    Extractive,
    Ollama,
    Speech,
    Unavailable,
    Whisper,
    frames,
)
from .registry import Registry, fingerprint

DISCLOSURE = {
    "video": "Prompt and three sampled JPEG frames at 0%, 45% and 85%. No audio.",
    "vision": "Prompt and a re-encoded JPEG of the selected image.",
    "transcription": "Local speech recognition using the selected audio track.",
}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def price(profile, usage):
    if not profile.external:
        return usage.model_copy(update={"cost_usd": 0})
    rates = profile.input_per_million, profile.output_per_million
    if usage.cost_usd is None and None not in (
        *rates,
        usage.input_tokens,
        usage.output_tokens,
    ):
        return Tokens(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cost_usd=(usage.input_tokens * rates[0] + usage.output_tokens * rates[1])
            / 1e6,
        )
    return usage


class Gateway:
    def __init__(
        self,
        store,
        transcripts,
        ffmpeg="ffmpeg",
        capacity=available,
        *,
        master_key=None,
    ):
        self.store = store
        self.registry = Registry(store.root, master_key)
        self.transcripts = transcripts
        self.ffmpeg = ffmpeg
        self.capacity = capacity
        cli = AgentClient()
        http = Ollama()
        self.adapters: dict[str, Adapter] = {
            "numpy": Extractive(),
            "codex": cli,
            "claude": cli,
            "ollama": http,
            "ollama_api": http,
            "whisper": Whisper(store, transcripts),
            "flite": Speech(ffmpeg),
            "comfyui": Comfy(),
            "comfy_api": Comfy(),
        }

    def _asset(self, project, req):
        if req.capability not in MEDIA:
            return None
        asset = next(
            (a for a in self.store.load(project).assets if a.id == req.asset_id), None
        )
        if (
            not asset
            or not {
                "video": asset.kind == "video" and asset.duration_us,
                "vision": asset.kind == "image",
                "transcription": asset.has_audio,
            }[req.capability]
        ):
            raise InvalidEdit("Select a compatible asset in this project.")
        return asset

    def plan(self, run, task_id):
        task = next((t for t in run.workflow.tasks if t.id == task_id), None)
        if not task or not isinstance(task.action, Inference):
            raise InvalidEdit("Choose a model task.")
        req = task.action
        facts = ""
        if task.needs and req.capability == "reasoning":
            facts = run.reasoning_facts(task)
            req = req.model_copy(
                update={"prompt": req.prompt + "\nProduction facts. " + facts}
            )
        if task.needs and req.capability in MEDIA:
            source = run.tasks[task.needs[0]].artifact
            if source is None:
                raise InvalidEdit("Wait for import to finish.")
            req = req.model_copy(update={"asset_id": source.asset_id})
        version, settings = self.registry.settings()
        routes = tuple(
            p
            for p in settings.profiles
            if p.enabled
            and p.provider != "comfy_api"
            and req.capability in p.capabilities
            and (req.profile is None or req.profile == p.id)
        )
        if not settings.fallback:
            routes = routes[:1]
        asset = self._asset(run.project_id, req)
        media_hash = None
        if asset:
            media_hash = digest(self.store.media_path(run.project_id, asset.id))
            if task.needs and media_hash != source.sha256:
                raise EditConflict("Imported media changed.")
        signature = fingerprint(
            [
                str(run.id),
                task_id,
                req.model_dump(mode="json"),
                media_hash,
                version,
                settings.model_dump(mode="json"),
            ]
        )
        return (
            Plan(
                version=version,
                digest=signature,
                routes=routes,
                external=any(p.external for p in routes),
                disclosure=("Also sharing these production facts. " + facts)
                if facts
                else DISCLOSURE.get(
                    req.capability, "Prompt text only. No project media."
                ),
            ),
            req,
            asset,
            media_hash,
            settings.cache,
        )

    def authorize(self, run, task_id, approval: Approval | None):
        plan, *_ = self.plan(run, task_id)
        if not plan.routes:
            raise InvalidEdit("Enable a model for this capability in Models.")
        if (
            not approval
            or approval.digest != plan.digest
            or (plan.external and not approval.allow_external)
        ):
            raise InvalidEdit(
                "Review the current destinations and explicitly authorize external transmission."
            )
        return plan.digest

    def execute(self, ctx):
        plan, req, asset, media_hash, cache = self.plan(ctx.run, ctx.task.id)
        if ctx.run.tasks[ctx.task.id].model_grant != plan.digest:
            raise InvalidEdit(
                "Approved model settings or media changed. Start a new workflow."
            )
        for p in plan.routes:
            ctx.check()
            ctx.report(f"Requesting {req.capability} from {p.id}", 10)
            call = Call(
                req, ctx.run.project_id, ctx.stop, asset, settings_version=plan.version
            )
            try:
                return self._attempt(p, call, media_hash, cache)
            except Unavailable:
                ctx.report(f"{p.id} could not complete this request", 10)
        raise InvalidEdit(
            "No approved model succeeded. Check Models for availability, usage and resource limits."
        )

    def direct(self, provider, context, stop, contract, instruction):
        # Existing consent explicitly names one agent. Never fall back or use
        # user-configured credentials for editor proposals.
        name = next(k for k, v in CONTRACTS.items() if v is contract)
        req = Inference(capability="reasoning", prompt="Editor proposal", contract=name)
        profile = Profile(
            id=provider, provider=provider, model="default", capabilities=("reasoning",)
        )
        try:
            return self._attempt(
                profile,
                Call(req, None, stop, context=context, instruction=instruction),
                None,
                False,
            )[0].output
        except InterruptedError as exc:
            raise agent.AgentCancelled() from exc
        except Unavailable as exc:
            raise agent.AgentError(
                "The selected agent could not produce a valid proposal."
            ) from exc

    def _save(self, project, file: Binary):
        data = file.content
        if not {
            "audio/wav": data.startswith(b"RIFF") and data[8:12] == b"WAVE",
            "image/png": data.startswith(b"\x89PNG\r\n\x1a\n"),
            "video/mp4": data[4:8] == b"ftyp",
        }.get(file.mime):
            raise ValueError()
        result = Generated(
            mime=file.mime, sha256=hashlib.sha256(data).hexdigest(), size=len(data)
        )
        root = self.store.exports_directory(project)
        root.mkdir(exist_ok=True)
        with NamedTemporaryFile(dir=root, delete=False) as temp:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
        Path(temp.name).replace(root / ("model-" + result.sha256))
        return result

    def file(self, project, result):
        path = self.store.exports_directory(project) / ("model-" + result.sha256)
        if (
            path.is_symlink()
            or not path.is_file()
            or path.stat().st_size != result.size
            or digest(path) != result.sha256
        ):
            raise ExportNotFound("Generated media unavailable.")
        return path

    def _attempt(self, p, call, media_hash, cache):
        started = monotonic()
        req = call.request
        status = "error"
        acquired = False
        result = cache_id = None

        def latency():
            return round((monotonic() - started) * 1000)

        try:
            call.check()
            secret = self.registry.key(p) if p.provider == "ollama_api" else None
            if p.provider == "ollama_api" and not secret:
                raise Unavailable()
            if p.provider == "comfyui":
                call.graph = Comfy.graph(p)
            if cache:
                cache_id = fingerprint(
                    [
                        "gateway-v1",
                        str(call.project),
                        req.model_dump(mode="json"),
                        media_hash,
                        p.model_dump(mode="json"),
                        call.graph,
                        call.settings_version if p.external else None,
                    ]
                )
                previous = self.registry.cached(cache_id)
                if previous:
                    try:
                        if isinstance(previous.output, Generated):
                            self.file(call.project, previous.output)
                        if req.capability == "transcription":
                            self.transcripts.load(
                                self.store, call.project, previous.output
                            )
                    except ProjectError:
                        pass
                    else:
                        status = "cached"
                        call.usage = Tokens(input_tokens=0, output_tokens=0, cost_usd=0)
                        return previous.model_copy(
                            update={"usage": call.usage, "latency_ms": latency()}
                        ), True
            if not p.external:
                free = self.capacity(p.gpu_mib > 0)
                if (
                    p.cpu > free.cpu
                    or p.ram_mib > free.ram_mib
                    or p.gpu_mib > free.gpu_mib
                ):
                    status = "capacity"
                    raise Unavailable()
            if (
                not p.external
                and p.provider != "whisper"
                or req.capability in {"vision", "video"}
            ):
                acquired = heavy_work.acquire(blocking=False)
                if not acquired:
                    status = "capacity"
                    raise Unavailable()
            if req.capability in {"vision", "video"}:
                path = self.store.media_path(call.project, call.asset.id)
                before = media_fingerprint(path)
                call.images = frames(self.store, call, self.ffmpeg)
                if before != media_fingerprint(path) or digest(path) != media_hash:
                    raise InvalidEdit("Media changed after consent.")
            call.check()
            if (
                call.settings_version is not None
                and self.registry.settings()[0] != call.settings_version
            ):
                raise EditConflict("Model settings changed. Review a new request.")
            output = self.adapters[p.provider].invoke(p, call, secret)
            call.check()
            if req.capability == "transcription":
                valid = isinstance(output, UUID)
            elif req.capability in {"speech", "image_generation", "video_generation"}:
                valid = (
                    isinstance(output, Binary)
                    and output.mime
                    == {
                        "speech": "audio/wav",
                        "image_generation": "image/png",
                        "video_generation": "video/mp4",
                    }[req.capability]
                )
                if valid:
                    output = self._save(call.project, output)
            elif req.capability == "embedding":
                valid = isinstance(output, tuple) and 0 < len(output) <= 65536
            else:
                valid = isinstance(output, req.response_type)
            if not valid:
                raise ValueError()
            call.usage = price(p, call.usage)
            result = Completion(
                capability=req.capability,
                profile=p.id,
                provider=p.provider,
                model=p.model,
                output=output,
                usage=call.usage,
                latency_ms=latency(),
            )
            status = "success"
            return result, False
        except (InterruptedError, agent.AgentCancelled):
            status = "cancelled"
            raise InterruptedError() from None
        except EditConflict:
            if (
                call.settings_version is not None
                and self.registry.settings()[0] != call.settings_version
            ):
                raise
            status = "capacity"
            raise Unavailable() from None
        except InvalidEdit:
            raise
        except agent.AgentError:
            if call.project is None:
                raise
            raise Unavailable() from None
        except Unavailable:
            if status == "error":
                status = "unavailable"
            raise
        except (ValidationError, ValueError, KeyError, TypeError, IndexError):
            status = "invalid"
            raise Unavailable() from None
        except Exception:
            # Transport exceptions may include credentials, prompts or server bodies.
            raise Unavailable() from None
        finally:
            if acquired:
                heavy_work.release()
            if status != "success":
                call.usage = price(p, call.usage)
            self.registry.record(
                Usage(
                    **call.usage.model_dump(),
                    timestamp=time(),
                    profile=p.id,
                    provider=p.provider,
                    model=p.model,
                    capability=req.capability,
                    status=status,
                    latency_ms=latency(),
                ),
                cache_id,
                result,
            )

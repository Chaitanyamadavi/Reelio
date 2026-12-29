"""Scene generation routes, pinned consent, and publication into the project."""

from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, time

import httpx

from reelio_core.errors import EditConflict, InvalidEdit
from reelio_core.probe import probe_media
from reelio_render.control import RenderControl, render_control
from reelio_render.errors import RenderFailed
from reelio_render.generation import prepare_upload, render_scene

from .generation_models import Generate, Quote, SceneResult
from .models import Inference, Profile, Usage
from .providers import Call, Comfy, Unavailable
from .registry import fingerprint
from .service import digest


@dataclass
class Route:
    profile: Profile | None
    version: int
    graph: dict | None
    slots: dict
    media: dict
    hashes: dict
    quote: Quote


def graph_slots(graph):
    slots = {}
    try:
        if not isinstance(graph, dict) or any(
            not isinstance(node, dict)
            or not isinstance(node.get("inputs"), dict)
            or not isinstance(node.get("class_type"), str)
            for node in graph.values()
        ):
            raise Unavailable()
        if (
            sum(n["class_type"] == "SaveVideo" for n in graph.values()) != 1
            or sum(
                n["class_type"] == "CLIPTextEncode"
                and n["inputs"].get("text") == "REELIO_PROMPT"
                for n in graph.values()
            )
            != 1
        ):
            raise Unavailable()
        for node_id, node in graph.items():
            kind = node["class_type"]
            if kind not in ("LoadImage", "LoadVideo"):
                continue
            field = "image" if kind == "LoadImage" else "file"
            tag = node["inputs"].get(field)
            if (
                tag not in ("REELIO_SOURCE", "REELIO_REFERENCE")
                or tag in slots
                or (tag == "REELIO_REFERENCE" and kind != "LoadImage")
            ):
                raise Unavailable()
            slots[tag] = (node_id, field, "image" if kind == "LoadImage" else "video")
    except (TypeError, AttributeError, KeyError) as exc:
        raise Unavailable() from exc
    return slots


def load_graph(profile):
    try:
        graph = Comfy.graph(profile)
        return graph, graph_slots(graph)
    except (Unavailable, OSError, ValueError) as exc:
        raise InvalidEdit(
            "Install a valid video graph with the required prompt and visual inputs."
        ) from exc


def catalog(gateway):
    _, settings = gateway.registry.settings()
    result = []
    for p in settings.profiles:
        if (
            not p.enabled
            or p.provider not in ("comfy_api", "comfyui")
            or "video_generation" not in p.capabilities
        ):
            continue
        problem = ""
        slots = {}
        try:
            _, slots = load_graph(p)
            if p.external and not gateway.registry.key(p):
                problem = "Configure the encrypted credential."
        except InvalidEdit as exc:
            problem = str(exc)
        result.append(
            dict(
                id=p.id,
                engine=p.provider,
                model=p.model,
                destination=p.endpoint,
                usd=p.usd_per_scene or 0,
                source=slots["REELIO_SOURCE"][2] if "REELIO_SOURCE" in slots else None,
                reference="REELIO_REFERENCE" in slots,
                problem=problem,
            )
        )
    return result


def resolve(gateway, project, action: Generate, run_id, task_id, attempt):
    store = gateway.store
    assets = {a.id: a for a in store.load(project).assets}
    shot = action.shot
    media = {}

    def require(key, kinds):
        if key is None:
            return
        if key not in assets or assets[key].kind not in kinds:
            raise InvalidEdit("Select compatible media from this project.")
        media[key] = store.media_path(project, key)

    source = shot.source_id
    expected = {"image": {"image"}, "screenshot": {"image"}, "stylize": {"video"}}
    require(source, expected.get(shot.workflow, {"image", "video"}))
    require(shot.take_id, {"video"})
    require(shot.background_id, {"image", "video"})
    ref = action.continuity.reference_id
    if shot.engine != "manual":
        require(ref, {"image"})
    primary = source or shot.take_id
    if shot.offset_ms and (
        not primary
        or not assets[primary].duration_us
        or shot.offset_ms * 1000 >= assets[primary].duration_us
    ):
        raise InvalidEdit("Choose a start within the selected video.")
    graph = profile = None
    slots = {}
    version = 0
    uploads = []
    if shot.profile:
        version, settings = gateway.registry.settings()
        profile = next(
            (
                p
                for p in settings.profiles
                if p.id == shot.profile
                and p.enabled
                and p.provider == shot.engine
                and "video_generation" in p.capabilities
            ),
            None,
        )
        if not profile:
            raise InvalidEdit("Choose an enabled video model.")
        graph, slots = load_graph(profile)
        if profile.external and not gateway.registry.key(profile):
            raise InvalidEdit("Set the API credential in Models and usage.")
        for tag, key in (
            ("REELIO_SOURCE", source if shot.workflow != "replace" else None),
            ("REELIO_REFERENCE", ref),
        ):
            if (tag in slots) != bool(key) or (
                key and slots[tag][2] != assets[key].kind
            ):
                raise InvalidEdit(
                    "The model graph's visual inputs must match the chosen source and shared image."
                )
            if key:
                uploads.append(key)
    # Only transmitted assets need to be bound to a grant. Avoid reading
    # feature-length sources for every scene at submission time.
    hashes = (
        {str(k): digest(media[k]) for k in set(uploads)}
        if action.remote and attempt
        else {}
    )
    purpose = {
        "product": "Product advertisement with a hero reveal",
        "promo": "Website or application feature demonstration",
        "intro": "Cinematic opening title",
        "outro": "Cinematic closing shot with a fade to black",
        "screenshot": "Animate the supplied screenshot, preserving interface details",
        "stylize": "Restyle the supplied footage while retaining subject motion",
        "image": "Animate the supplied image",
        "text": "Create a video scene",
        "background": "Animated background",
        "replace": "Background plate only, leave the foreground clear",
    }[shot.workflow]
    prompt = (
        f"{purpose}, {shot.seconds} seconds, {shot.movement} camera, {shot.style} style. "
        f"{shot.prompt}\nContinuity: {action.continuity.direction}. Accent {action.continuity.accent}."
    )
    seed = action.continuity.seed + shot.variant
    quote = Quote(
        prompt=prompt,
        seed=seed,
        destination=profile.endpoint if profile else "Local",
        model=profile.model
        if profile
        else "Procedural battle rig"
        if shot.battle and shot.engine == "motion"
        else ("FFmpeg motion graphics" if shot.engine == "motion" else "Imported take"),
        estimated_usd=(profile.usd_per_scene or 0) if profile else 0,
        uploads=tuple(uploads),
        disclosure="Installed graph, prompt, shared direction and seed. Selected images are re-encoded. Video is trimmed to the scene window and sent without audio. The server may retain inputs and charge even after cancellation."
        if profile
        else "Local processing only.",
        digest=fingerprint(
            [
                str(project),
                str(run_id),
                task_id,
                attempt,
                action.model_dump(mode="json"),
                hashes,
                prompt,
                seed,
                version,
                graph,
                profile.model_dump(mode="json") if profile else None,
            ]
        ),
    )
    return Route(profile, version, graph, slots, media, hashes, quote)


def review(gateway, run, task_id):
    task = next((t for t in run.workflow.tasks if t.id == task_id), None)
    if (
        not task
        or not isinstance(task.action, Generate)
        or not task.action.remote
        or run.tasks[task_id].status != "approval"
    ):
        raise InvalidEdit("Choose an external scene waiting for review.")
    return resolve(
        gateway,
        run.project_id,
        task.action,
        run.id,
        task.id,
        run.tasks[task.id].attempts + 1,
    ).quote


def generate_model(gateway, ctx, route, folder):
    action = ctx.task.action
    shot = action.shot
    p = route.profile
    if not p.external:
        free = gateway.capacity(p.gpu_mib > 0)
        if p.cpu > free.cpu or p.ram_mib > free.ram_mib or p.gpu_mib > free.gpu_mib:
            raise InvalidEdit("Insufficient resources for the selected local model.")
    call = Call(
        Inference(
            capability="video_generation", profile=p.id, prompt=route.quote.prompt
        ),
        ctx.run.project_id,
        ctx.stop,
        graph=route.graph,
    )
    for node in call.graph.values():
        for key, value in node["inputs"].items():
            if value == "REELIO_SEED":
                node["inputs"][key] = route.quote.seed
            elif value == "REELIO_SECONDS":
                node["inputs"][key] = shot.seconds
    ctx.report("Preparing model inputs", 15)
    for tag, (node, field, kind) in route.slots.items():
        key = (
            shot.source_id if tag == "REELIO_SOURCE" else action.continuity.reference_id
        )
        call.uploads[node, field] = prepare_upload(
            gateway.ffmpeg, folder, tag, route.media[key], kind, shot
        )
    if action.remote and any(
        digest(route.media[k]) != route.hashes[str(k)] for k in set(route.quote.uploads)
    ):
        raise EditConflict("A visual input changed. Review the scene again.")
    secret = gateway.registry.key(p) if p.external else None
    if (p.external and not secret) or gateway.registry.settings()[0] != route.version:
        raise EditConflict("Model settings changed. Review the scene again.")
    ctx.check()
    started = monotonic()
    status = "error"
    try:
        ctx.report("Generating with " + p.id, 25)
        output = gateway.adapters[p.provider].invoke(p, call, secret)
        ctx.check()
        if output.mime != "video/mp4" or output.content[4:8] != b"ftyp":
            raise InvalidEdit("The model did not return an MP4 video.")
        path = folder / "generated.mp4"
        path.write_bytes(output.content)
        if probe_media(path, path.name, gateway.store.ffprobe).kind != "video":
            raise InvalidEdit("Model output has no playable picture.")
        status = "success"
        return path
    except InterruptedError:
        status = "cancelled"
        raise
    except (
        Unavailable,
        httpx.HTTPError,
        KeyError,
        ValueError,
        TypeError,
        IndexError,
        OSError,
    ):
        raise RenderFailed(
            "Generation service unavailable or invalid output. Check the model and its queue before retrying."
        ) from None
    finally:
        gateway.registry.record(
            Usage(
                timestamp=time(),
                profile=p.id,
                model=p.model,
                provider=p.provider,
                capability="video_generation",
                status=status,
                latency_ms=round((monotonic() - started) * 1000),
                cost_usd=None if p.external else 0,
            )
        )


def prior_scene(store, journal, project, task):
    previous = journal.get(project, task.action.reuse_from)
    old = next((t for t in previous.workflow.tasks if t.id == task.id), None)
    if (
        not old
        or not isinstance(old.action, Generate)
        or old.action.shot != task.action.shot
        or old.action.continuity != task.action.continuity
    ):
        raise InvalidEdit(
            "Regenerate changed scenes and all scenes affected by shared continuity changes."
        )
    result = previous.tasks[task.id].artifact
    if (
        not isinstance(result, SceneResult)
        or digest(store.media_path(project, result.asset_id)) != result.sha256
    ):
        raise InvalidEdit("Previous scene unavailable. Select it for regeneration.")
    return result.model_copy(update={"estimated_usd": 0, "reused": True})


def execute_scene(gateway, ctx):
    project = ctx.run.project_id
    action = ctx.task.action
    store = gateway.store
    if action.reuse_from:
        return prior_scene(store, ctx.journal, project, ctx.task), True
    state = ctx.run.tasks[ctx.task.id]
    route = resolve(gateway, project, action, ctx.run.id, ctx.task.id, state.attempts)
    if action.remote and route.quote.digest != state.model_grant:
        raise InvalidEdit("Scene, media or model changed after approval. Review again.")
    current = store.load(project)
    asset = next((a for a in current.assets if a.id == ctx.token), None)
    cached = asset is not None
    if not asset:
        root = store.exports_directory(project)
        root.mkdir(exist_ok=True)
        control = render_control.set(RenderControl("eco", ctx.stop))
        try:
            with TemporaryDirectory(dir=root, prefix=".scene-") as d:
                folder = Path(d)
                ctx.report("Preparing scene", 5)
                generated = (
                    generate_model(gateway, ctx, route, folder)
                    if route.profile
                    else None
                )
                r = current.settings.resolution
                if action.shot.battle:
                    from reelio_core.camera_models import Canvas
                    from reelio_core.canvas import canvas_size

                    r = canvas_size(
                        current,
                        Canvas(aspect=action.shot.battle.direction.aspect, edge=720),
                    )
                scale = (
                    1 if action.shot.battle else min(1, 1280 / max(r.width, r.height))
                )
                size = (
                    max(2, round(r.width * scale / 2) * 2),
                    max(2, round(r.height * scale / 2) * 2),
                )
                ctx.report("Rendering scene", 55)
                output = render_scene(
                    gateway.ffmpeg,
                    folder,
                    action,
                    size,
                    route.media,
                    ctx.report,
                    generated,
                )
                ctx.check()
                ctx.report("Importing finished take", 96)
                if probe_media(output, output.name, store.ffprobe).kind != "video":
                    raise RenderFailed("The scene did not produce a video.")
                asset = store.finish_resumable_media(
                    project,
                    ctx.token,
                    f"{ctx.task.id}-{ctx.token.hex[:8]}.mp4",
                    output,
                    False,
                )
        finally:
            render_control.reset(control)
    return SceneResult(
        asset_id=asset.id,
        sha256=digest(store.media_path(project, asset.id)),
        duration_us=asset.duration_us,
        provider=action.shot.engine,
        model=route.quote.model,
        estimated_usd=route.quote.estimated_usd,
    ), cached

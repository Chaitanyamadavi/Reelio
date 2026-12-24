"""Adapters to Reelio's existing engines. No arbitrary commands or user paths."""

import hashlib
from pathlib import Path
from time import sleep
from uuid import uuid5

from reelio_core.cut import AddClip, apply_cut
from reelio_core.errors import EditConflict, ExportNotFound, InvalidEdit
from reelio_core.resources import heavy_work
from reelio_core.store import media_fingerprint
from reelio_director.models import CreativeBrief
from reelio_director.plans import simulate_edit, timeline_asset_ids
from reelio_intelligence.models import Indexed
from reelio_render.analysis import analyze_audio
from reelio_render.errors import RenderFailed
from reelio_render.jobs import output_identity
from reelio_render.visual_analysis import analyze_picture

from .models import Analysis, Selection, Source, Timeline, Video
from .repository import key_for
from .scheduler import Busy, Context


def file_hash(path: Path, check):
    before = media_fingerprint(path)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            check()
            digest.update(chunk)
    if before != media_fingerprint(path):
        raise EditConflict("Media changed during processing.")
    return digest.hexdigest()


def video_path(store, project, video: Video):
    path = store.exports_directory(project) / f"{video.job_id}.mp4"
    if not output_identity(path) or path.stat().st_size != video.size:
        raise ExportNotFound("The workflow video is unavailable.")
    return path


class Engines:
    def __init__(
        self, store, exports, transcripts, finish_upload, gateway=None, delegate=None
    ):
        self.delegate = delegate
        self.gateway = gateway
        self.store = store
        self.exports = exports
        self.transcripts = transcripts
        self.finish_upload = finish_upload

    def __call__(self, ctx: Context):
        project = ctx.run.project_id
        action = ctx.task.action
        match action.kind:
            case "media_index" | "clip_speech":
                from reelio_intelligence.engine import execute

                path = self._source(ctx, ctx.inputs[0])
                if not heavy_work.acquire(blocking=False):
                    raise Busy
                try:
                    return execute(
                        ctx, self.store, path, self.exports.ffmpeg, self.transcripts
                    )
                finally:
                    heavy_work.release()
            case "agent":
                return self.delegate(ctx), False
            case "generate":
                from reelio_gateway.generation import execute_scene

                if not heavy_work.acquire(blocking=False):
                    raise Busy
                try:
                    return execute_scene(self.gateway, ctx)
                finally:
                    heavy_work.release()
            case "model":
                return self.gateway.execute(ctx)
            case "import":
                if action.upload_id:
                    asset = self.finish_upload(
                        project, action.upload_id, self.store, workflow=True
                    ).asset
                else:
                    asset = next(
                        (
                            a
                            for a in self.store.load(project).assets
                            if a.id == action.asset_id
                        ),
                        None,
                    )
                if not asset or asset.kind != "video" or not asset.duration_us:
                    raise InvalidEdit("Choose a project video with a known duration.")
                path = self.store.media_path(project, asset.id)
                return Source(
                    asset_id=asset.id,
                    duration_us=asset.duration_us,
                    has_audio=asset.has_audio,
                    sha256=file_hash(path, ctx.check),
                ), False
            case "edit":
                return self._edit(ctx), False
            case "render" | "export":
                return self._encode(ctx)

        item = ctx.inputs[0]
        if isinstance(item, Indexed):
            # A media index always has exactly one import edge. Reuse that
            # immutable source digest for downstream edit validation.
            parent = next(
                t for t in ctx.run.workflow.tasks if t.id == ctx.task.needs[0]
            )
            source = ctx.run.tasks[parent.needs[0]].artifact
            if not item.highlights or item.asset_id != source.asset_id:
                raise InvalidEdit("No highlight is available for this source.")
            best = item.highlights[0]
            # Keep the match visible even when a shorter clip is requested.
            anchor = max(
                best.start_us,
                (best.match_us or best.evidence.start_us) - action.duration_us // 2,
            )
            item = Analysis(source=source, activity_us=anchor)
        key = key_for(
            [
                "workflow-analysis-v1",
                self.exports.ffmpeg,
                action.model_dump(mode="json"),
                item.model_dump(mode="json"),
            ]
        )
        if action.kind == "analyze":
            path = self._source(ctx, item)
        if cached := ctx.journal.cached(project, key):
            return cached, True
        if action.kind == "analyze":
            ctx.report("Measuring source activity", 10)
            try:
                if item.has_audio:
                    audio = analyze_audio(path, self.exports.ffmpeg, ctx.stop)
                    result = Analysis(
                        source=item,
                        activity_us=audio.activity[0].start_us
                        if audio.activity
                        else None,
                    )
                else:
                    picture = analyze_picture(
                        path, 0, item.duration_us, "eco", ctx.stop
                    )
                    result = Analysis(source=item, exposure=picture.exposure)
            except EditConflict as exc:
                raise Busy from exc
        else:
            duration = min(action.duration_us, item.source.duration_us)
            start = action.start_us
            if start is None:
                start = min(item.activity_us or 0, item.source.duration_us - duration)
            if start >= item.source.duration_us:
                raise InvalidEdit("The requested clip starts outside the source.")
            result = Selection(
                source=item.source,
                start_us=start,
                end_us=min(start + duration, item.source.duration_us),
            )
        ctx.check()
        ctx.journal.put(project, key, result)
        return result, False

    def _source(self, ctx, item):
        path = self.store.media_path(ctx.run.project_id, item.asset_id)
        if file_hash(path, ctx.check) != item.sha256:
            raise EditConflict("The workflow source changed. Start a new workflow.")
        return path

    def _edit(self, ctx):
        project = ctx.run.project_id
        revision = next(
            (i.revision for i in ctx.inputs if isinstance(i, Timeline)),
            ctx.run.workflow.revision,
        )
        committed = self.store.planned_edit_revision(project, ctx.token)
        if committed is not None:
            return Timeline(revision=committed)
        snapshot = self.store.export_snapshot(project, revision)
        selected = [i for i in ctx.inputs if isinstance(i, Selection)]
        for index, item in enumerate(selected):
            self._source(ctx, item.source)
            timeline = apply_cut(
                snapshot,
                AddClip(
                    asset_id=item.source.asset_id,
                    clip_id=uuid5(ctx.token, str(index)),
                    source_start_us=item.start_us,
                    source_end_us=item.end_us,
                ),
            )
            snapshot = snapshot.model_copy(update={"timeline": timeline})
        if spec := ctx.run.workflow.production:
            review, *sources = ctx.inputs
            plan = review.output.plan
            if plan.brief.sources != spec.sources or plan.target_revision != revision:
                raise EditConflict(
                    "Review the production against the current revision."
                )
            for source in sources:
                self._source(ctx, source)
            self.delegate.validate(project, plan)
            snapshot = simulate_edit(
                snapshot,
                plan.stages[0].action,
                plan.brief,
                self.store,
                self.transcripts,
            )
        elif treatment := ctx.task.action.treatment:
            sources = tuple(dict.fromkeys(i.source.asset_id for i in selected))
            brief = CreativeBrief(objective=ctx.run.workflow.name, sources=sources)
            snapshot = simulate_edit(
                snapshot, treatment, brief, self.store, self.transcripts
            )
        ctx.check()
        committed = self.store.apply_planned_edit(
            project, revision, ctx.token, lambda _: snapshot.timeline
        )
        return Timeline(revision=committed)

    def _encode(self, ctx):
        project = ctx.run.project_id
        action = ctx.task.action
        preview = action.kind == "render"
        revision = ctx.inputs[0].revision if ctx.inputs else ctx.run.workflow.revision
        snapshot = self.store.export_snapshot(project, revision)
        if action.canvas:
            snapshot = snapshot.model_copy(
                update={
                    "timeline": snapshot.timeline.model_copy(
                        update={"canvas": action.canvas}
                    )
                }
            )
        used = timeline_asset_ids(snapshot.timeline)
        hashes = {
            str(a.id): file_hash(self.store.media_path(project, a.id), ctx.check)
            for a in snapshot.assets
            if a.id in used
        }
        for state in ctx.run.tasks.values():
            source = state.artifact
            if (
                isinstance(source, Source)
                and source.asset_id in used
                and hashes[str(source.asset_id)] != source.sha256
            ):
                raise EditConflict("The workflow source changed. Start a new workflow.")
        # Render modes can differ between preview and final output. Both must
        # describe the same project settings, timeline and underlying media.
        input_hash = key_for(
            [
                revision,
                snapshot.settings.model_dump(mode="json"),
                snapshot.timeline.model_dump(mode="json"),
                hashes,
            ]
        )
        if not preview and ctx.inputs[0].input_hash != input_hash:
            raise EditConflict("The preview inputs changed. Review a new preview.")
        if not preview and ctx.run.workflow.production:
            reviewed = ctx.inputs[0]
            if (
                file_hash(video_path(self.store, project, reviewed), ctx.check)
                != reviewed.sha256
            ):
                raise EditConflict(
                    "The inspected preview changed. Review a new preview."
                )
        key = key_for(
            [
                "workflow-video-v1",
                self.exports.ffmpeg,
                action.kind,
                action.mode,
                input_hash,
            ]
        )
        ctx.journal.bind_encode(ctx.token, key)
        if preview and isinstance(cached := ctx.journal.cached(project, key), Video):
            try:
                path = video_path(self.store, project, cached)
                if file_hash(path, ctx.check) == cached.sha256:
                    return cached, True
            except ExportNotFound:
                pass
        # ExportJobs publishes by atomic rename. The same task UUID identifies
        # a completed MP4 even after a crash just before the journal checkpoint.
        path = self.store.exports_directory(project) / f"{ctx.token}.mp4"
        if not output_identity(path):
            ctx.check()
            try:
                job = self.exports.start(
                    self.store,
                    project,
                    revision,
                    mode=action.mode,
                    preview=preview,
                    job_id=ctx.token,
                    canvas_override=action.canvas,
                )
            except EditConflict as exc:
                self.store.export_snapshot(project, revision)
                raise Busy from exc
            cancelled = False
            while job.status in ("queued", "running"):
                if ctx.stop.is_set() and not cancelled:
                    self.exports.cancel(project, job.id)
                    cancelled = True
                ctx.report(job.stage or "Preparing output", job.progress)
                sleep(0.1)
                job = self.exports.get(project, job.id)
            if job.status != "succeeded":
                raise RenderFailed(job.error or "Render cancelled.")
        result = Video(
            kind=action.kind,
            revision=revision,
            job_id=ctx.token,
            input_hash=input_hash,
            sha256=file_hash(path, ctx.check),
            size=path.stat().st_size,
        )
        if preview:
            ctx.journal.put(project, key, result)
        return result, False

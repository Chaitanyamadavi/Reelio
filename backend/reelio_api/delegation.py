"""Trusted adapters between production decisions and Reelio tools."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import httpx
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import ValidationError

from reelio_core.camera import RATIOS, output_resolution
from reelio_core.errors import EditConflict, InvalidEdit
from reelio_core.models import Timeline
from reelio_core.resources import heavy_work
from reelio_director.models import Format, Render
from reelio_director.plans import Plan
from reelio_director.reference import inspect_render
from reelio_gateway.models import Completion, Recommendation
from reelio_mcp.client import ReelioClient
from reelio_render.control import RenderControl, render_control
from reelio_workflow import agents
from reelio_workflow.executors import file_hash, video_path
from reelio_workflow.models import Analysis, Source, Video
from reelio_workflow.production import CHOICES, Inspection, Receipt, Review, Role
from reelio_workflow.scheduler import Busy, Context

# Other roles receive only the artifacts on their incoming DAG edges.
PERMISSIONS = {
    "planning": {"get_project"},
    "media": {"get_media_metadata"},
    "quality": {"validate_editing_plan", "inspect_render"},
}


def authorize(role: Role, tool: str):
    if tool not in PERMISSIONS.get(role, ()):
        raise InvalidEdit(f"{role} does not have permission to use {tool}.")


class Delegation:
    def __init__(self, app, store, director):
        self.app = app
        self.store = store
        self.director = director

    async def _read(self, ctx: Context):
        project = ctx.run.project_id
        role = ctx.task.action.role
        # Use the same MCP read tools and FastAPI routes in-process, with no import roots.
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://127.0.0.1",
            headers={"x-reelio-client": "mcp"},
        ) as http:
            api = ReelioClient(http, (), frozenset({project}))
            if role == "planning":
                authorize(role, "get_project")
                snapshot = await api.get_project(project)
                if snapshot.revision != ctx.run.workflow.revision:
                    raise EditConflict("The timeline changed. Start a new production.")
                timeline = snapshot.project.timeline
                clips = [c for t in timeline.tracks for c in t.clips]
                durations = {
                    s.asset_id: s.duration_us
                    for s in ctx.inputs
                    if isinstance(s, Source)
                }
                starter = None
                if (
                    len(clips) == 1
                    and clips[0].source_start_us == clips[0].timeline_start_us == 0
                    and durations.get(clips[0].asset_id) == clips[0].source_end_us
                ):
                    starter = clips[0].id
                if (clips and starter is None) or timeline != Timeline(
                    tracks=timeline.tracks,
                    output_aspect_ratio=timeline.output_aspect_ratio,
                ):
                    raise InvalidEdit(
                        "Use an empty timeline or a single unedited clip included in the selected sources."
                    )
                settings = snapshot.project.settings
                size = output_resolution(
                    settings.resolution, timeline.output_aspect_ratio
                )
                aspect = next(
                    (
                        key
                        for key, (w, h) in RATIOS.items()
                        if size.width * h == size.height * w
                    ),
                    None,
                )
                if not aspect:
                    raise InvalidEdit(
                        "Choose a 16:9, 9:16, 1:1 or 4:5 project for production."
                    )
                try:
                    return Format(
                        resolution=size, aspect=aspect, frame_rate=settings.frame_rate
                    ), starter
                except ValidationError as exc:
                    raise InvalidEdit(
                        "Use a supported Director frame rate and even resolution up to 4K."
                    ) from exc
            authorize(role, "get_media_metadata")
            for item in ctx.inputs:
                if isinstance(item, Analysis):
                    ctx.check()
                    source = item.source
                    if source.asset_id not in ctx.run.workflow.production.sources:
                        raise InvalidEdit("Source outside this production.")
                    asset = await api.get_media_metadata(project, source.asset_id)
                    if (
                        asset.duration_us != source.duration_us
                        or asset.has_audio != source.has_audio
                    ):
                        raise EditConflict(
                            "Source metadata changed. Start a new production."
                        )

    def validate(self, project: UUID, plan: Plan):
        validation = self.director.validate(self.store, project, plan)
        if not validation.valid:
            raise InvalidEdit(
                next(f.message for f in validation.findings if f.level == "error")
            )
        if validation.duration_us != plan.brief.duration_us:
            raise InvalidEdit("The assembly does not meet the target duration.")
        return validation

    def _inspect(self, ctx: Context, review: Review, video: Video):
        project = ctx.run.project_id
        path = video_path(self.store, project, video)
        if file_hash(path, ctx.check) != video.sha256:
            raise EditConflict("Preview content changed. Review a fresh preview.")
        record = Render(
            id=video.job_id,
            project_id=project,
            revision=video.revision,
            preview=True,
            mode="eco",
            expected=review.plan.brief.format,
            expected_duration_us=review.validation.duration_us,
        )
        if not heavy_work.acquire(blocking=False):
            raise Busy
        control = RenderControl(record.mode, ctx.stop)
        token = render_control.set(control)
        try:
            with TemporaryDirectory() as work:
                report = inspect_render(
                    path,
                    record,
                    Path(work) / "frames",
                    control,
                    self.director.ffmpeg,
                    self.director.ffprobe,
                )
        finally:
            render_control.reset(token)
            heavy_work.release()
        for item in report.findings:
            if item.level == "error":
                raise InvalidEdit(item.message)
        return Inspection(report=report.model_copy(update={"frames_available": ()}))

    def __call__(self, ctx: Context) -> Receipt:
        spec = ctx.run.workflow.production
        role = ctx.task.action.role
        inputs = {
            item.output.role: item.output
            for item in ctx.inputs
            if isinstance(item, Receipt)
        }
        model = next(
            (item for item in ctx.inputs if isinstance(item, Completion)), None
        )
        advice = model.output if model else None
        choice = (
            advice.choice if isinstance(advice, Recommendation) else CHOICES[role][0]
        )
        if choice not in CHOICES[role]:
            raise InvalidEdit(
                f"Unsupported {role} recommendation. Review this model's output."
            )
        tools = ()
        ctx.report(f"Evaluating {role} inputs", 10)
        if role in ("planning", "media"):
            try:
                result = asyncio.run(self._read(ctx))
            except ToolError as error:
                raise InvalidEdit(str(error)) from error
        match role:
            case "planning":
                settings, starter = result
                tools = ("get_project",)
                available = sum(
                    i.duration_us for i in ctx.inputs if isinstance(i, Source)
                )
                output = agents.planning(
                    ctx.run.project_id,
                    ctx.run.workflow.revision,
                    spec,
                    settings,
                    available,
                    choice,
                    starter,
                )
                summary = f"{output.brief.duration_us / 1e6:g} s · {output.brief.pace} pace · {settings.aspect}"
            case "media":
                tools = ("get_media_metadata",)
                output = agents.media(
                    inputs["planning"],
                    [a for a in ctx.inputs if isinstance(a, Analysis)],
                    choice,
                )
                summary = f"Sources measured · {len(output.cues)} · {choice} cues"
            case "story":
                output = agents.story(
                    inputs["planning"], inputs["media"], choice, advice
                )
                summary = output.synopsis
            case "editing":
                output = agents.editing(inputs["planning"], inputs["story"], choice)
                summary = f"{len(output.shots)} proposed shots in screenplay order"
            case "audio":
                output = agents.audio(inputs["planning"], inputs["media"], choice)
                summary = (
                    " · ".join(
                        k
                        for k, v in output.enhancement.model_dump().items()
                        if v is True
                    )
                    or "Original audio"
                )
            case "visual":
                output = agents.visual(inputs["planning"], inputs["story"], choice)
                summary = f"Grade {output.preset}" + (
                    f" · {output.title}" if output.title else ""
                )
            case "quality" if ctx.task.action.inspect:
                authorize(role, "inspect_render")
                tools = ("inspect_render",)
                output = self._inspect(ctx, inputs["quality"], ctx.inputs[1])
                summary = f"{output.report.sampled_frames} preview frames sampled · {output.report.frame_rate} fps"
            case "quality":
                authorize(role, "validate_editing_plan")
                tools = ("validate_editing_plan",)
                plan, changes = agents.quality(
                    inputs["planning"],
                    inputs["editing"],
                    inputs["audio"],
                    inputs["visual"],
                    choice,
                    spec.refinement_limit,
                    ctx.token,
                )
                for i, change in enumerate(changes):
                    ctx.report(change, 40 + i * 20)
                validation = self.validate(ctx.run.project_id, plan)
                output = Review(plan=plan, validation=validation, refinements=changes)
                summary = f"Validated {validation.edit_count} operations at revision {validation.revision} · {len(changes)} refinements"
            case "publishing":
                output = agents.publishing(
                    inputs["planning"],
                    inputs["story"],
                    inputs["inspection"].report,
                    choice,
                    advice,
                )
                summary = output.title
        ctx.report(summary[:250], 95)
        return Receipt(
            output=output,
            tools=tools,
            summary=summary,
            profile=model.profile if model else None,
        )

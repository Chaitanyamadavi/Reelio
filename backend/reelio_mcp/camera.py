from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from mcp.server.fastmcp import Context, FastMCP
from pydantic import BaseModel, Field

from reelio_api.camera import (
    ApplyPreset,
    BeatCamera,
    CameraOperation,
    DeleteEffect,
    Keyframes,
    MoveCamera,
    PresetEntry,
    PresetOptions,
    Reframe,
    SetAspect,
    SetCanvas,
    SetKeyframes,
    SetTransform,
    TrackCamera,
    TrackingPage,
)
from reelio_core.camera_models import (
    Aspect,
    CameraEffect,
    CameraKeyframe,
    Canvas,
    FramingOverride,
)
from reelio_core.canvas import CanvasChange
from reelio_core.cut import TimelineState
from reelio_core.schema import Timestamp
from reelio_render.control import Mode
from reelio_render.jobs import ExportStatus
from reelio_render.tracking import TrackingRequest, TrackingStatus

from .client import ReelioClient

Offset = Annotated[int, Field(ge=0, le=1_000_000)]
Limit = Annotated[int, Field(ge=1, le=100)]


class CameraReceipt(BaseModel):
    revision: int
    canvas: Canvas | None = None
    effect_count: int
    output_aspect_ratio: Aspect | None


class EffectPage(BaseModel):
    clip_framing: FramingOverride | None = None
    canvas: Canvas | None = None
    revision: int
    output_aspect_ratio: Aspect | None
    effects: list[CameraEffect]
    keyframes: list[CameraKeyframe] | None = None
    next_offset: int | None = None


def register_camera_tools(
    server: FastMCP, api: Callable[[Context], ReelioClient]
) -> None:
    async def edit(
        ctx: Context, project_id: UUID, revision: int, action: CameraOperation
    ) -> CameraReceipt:
        state = await api(ctx).request(
            TimelineState,
            "POST",
            f"/{project_id}/camera/edits",
            json={"revision": revision, "edit": action.model_dump(mode="json")},
            deadline=100,
            timeout=95,
        )
        return CameraReceipt(
            revision=state.revision,
            canvas=state.timeline.canvas,
            effect_count=len(state.timeline.camera),
            output_aspect_ratio=state.timeline.output_aspect_ratio,
        )

    @server.tool()
    async def set_video_canvas(
        ctx: Context, project_id: UUID, revision: Timestamp, change: CanvasChange
    ) -> CameraReceipt:
        """Set aspect, short edge or custom dimensions and optional background. Use framing.mode fit, fill, stretch, smart (track faces/motion), or manual (x/y centre offsets in canvas units and scale relative to fit). Supply clip_id for a clip override, reset to clear it. One undoable revision."""
        return await edit(ctx, project_id, revision, SetCanvas(change=change))

    @server.tool()
    async def analyze_subjects(
        ctx: Context, project_id: UUID, request: TrackingRequest
    ) -> TrackingStatus:
        """Queue lightweight local face analysis or track a user-supplied source region. Returns a job ID."""
        return await api(ctx).request(
            TrackingStatus,
            "POST",
            f"/{project_id}/camera/tracking",
            json=request.model_dump(mode="json"),
        )

    @server.tool()
    async def get_tracking_data(
        ctx: Context,
        project_id: UUID,
        job_id: UUID,
        subject_id: int | None = None,
        offset: Offset = 0,
        limit: Limit = 25,
    ) -> TrackingStatus | TrackingPage:
        """Poll local tracking progress and summaries. Supply a subject ID for paginated boxes and confidence scores."""
        path = f"/{project_id}/camera/tracking/{job_id}"
        if subject_id is None:
            return await api(ctx).request(TrackingStatus, "GET", path)
        return await api(ctx).request(
            TrackingPage,
            "GET",
            f"{path}/subjects/{subject_id}",
            params={"offset": offset, "limit": limit},
        )

    @server.tool()
    async def cancel_subject_analysis(
        ctx: Context, project_id: UUID, job_id: UUID
    ) -> TrackingStatus:
        """Request cancellation of a running or queued subject analysis job."""
        return await api(ctx).request(
            TrackingStatus, "POST", f"/{project_id}/camera/tracking/{job_id}/cancel"
        )

    @server.tool()
    async def track_subject(
        ctx: Context, project_id: UUID, revision: Timestamp, action: TrackCamera
    ) -> CameraReceipt:
        """Convert one selected subject's cached observations into an editable camera path."""
        return await edit(ctx, project_id, revision, action)

    @server.tool()
    async def get_camera_effects(
        ctx: Context,
        project_id: UUID,
        clip_id: UUID | None = None,
        offset: Offset = 0,
        limit: Limit = 25,
    ) -> EffectPage:
        """Read camera effects and output aspect. With a clip ID, page through its source-relative keyframes."""
        state = await api(ctx).request(TimelineState, "GET", f"/{project_id}/camera")
        effects = [
            effect
            for effect in state.timeline.camera
            if clip_id is None or effect.clip_id == clip_id
        ]
        points = effects[0].keyframes if clip_id is not None and effects else ()
        page = EffectPage(
            canvas=state.timeline.canvas,
            revision=state.revision,
            output_aspect_ratio=state.timeline.output_aspect_ratio,
            effects=[
                effect.model_copy(update={"keyframes": ()})
                for effect in (
                    effects if clip_id is not None else effects[offset : offset + limit]
                )
            ],
        )
        if clip_id is not None:
            page.clip_framing = next(
                (
                    c.framing
                    for t in state.timeline.tracks
                    for c in t.clips
                    if c.id == clip_id
                ),
                None,
            )
            page.keyframes = list(points[offset : offset + limit])
        remaining = len(effects) if clip_id is None else len(points)
        page.next_offset = offset + limit if offset + limit < remaining else None
        return page

    @server.tool()
    async def set_camera_transform(
        ctx: Context, project_id: UUID, revision: Timestamp, effect: CameraEffect
    ) -> CameraReceipt:
        """Set a clip's source-relative camera transform, crop, framing bounds and optional keyframes."""
        return await edit(
            ctx,
            project_id,
            revision,
            SetTransform(operation="set_transform", effect=effect),
        )

    @server.tool()
    async def add_camera_keyframes(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        clip_id: UUID,
        points: Keyframes,
    ) -> CameraReceipt:
        """Append distinct, editable offsets to an existing camera effect. Offsets are relative to the effect start."""
        return await edit(
            ctx,
            project_id,
            revision,
            SetKeyframes(
                operation="keyframes", clip_id=clip_id, points=points, append=True
            ),
        )

    @server.tool()
    async def edit_camera_keyframes(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        clip_id: UUID,
        points: Keyframes,
    ) -> CameraReceipt:
        """Replace an effect's ordered keyframes. Pass an empty list to retain only the static framing."""
        return await edit(
            ctx,
            project_id,
            revision,
            SetKeyframes(operation="keyframes", clip_id=clip_id, points=points),
        )

    @server.tool()
    async def delete_camera_effect(
        ctx: Context, project_id: UUID, revision: Timestamp, clip_id: UUID
    ) -> CameraReceipt:
        """Remove a clip's camera effect in one undoable timeline revision."""
        return await edit(
            ctx,
            project_id,
            revision,
            DeleteEffect(operation="delete_effect", clip_id=clip_id),
        )

    @server.tool()
    async def apply_camera_movement(
        ctx: Context, project_id: UUID, revision: Timestamp, action: MoveCamera
    ) -> CameraReceipt:
        """Generate editable keyframes for a configurable camera primitive."""
        return await edit(ctx, project_id, revision, action)

    @server.tool()
    async def apply_camera_preset(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        clip_id: UUID,
        options: PresetOptions,
    ) -> CameraReceipt:
        """Apply a parameterized camera recipe with optional cached tracking in one revision."""
        return await edit(
            ctx,
            project_id,
            revision,
            ApplyPreset(operation="preset", clip_id=clip_id, **dict(options)),
        )

    @server.tool()
    async def list_camera_presets(ctx: Context) -> list[PresetEntry]:
        """List Reelio's deterministic camera recipes."""
        return await api(ctx).request(
            list[PresetEntry], "GET", "/api/camera/presets", base=""
        )

    @server.tool()
    async def auto_reframe(
        ctx: Context, project_id: UUID, revision: Timestamp, action: Reframe
    ) -> CameraReceipt:
        """Change canvas aspect and apply center, fit, manual, or tracked reframing. Supply a selected tracking job for face or region tracking."""
        return await edit(ctx, project_id, revision, action)

    @server.tool()
    async def set_output_aspect_ratio(
        ctx: Context, project_id: UUID, revision: Timestamp, aspect: Aspect | None
    ) -> CameraReceipt:
        """Change the output aspect in the timeline. Pass null to return to the project's base dimensions."""
        return await edit(
            ctx, project_id, revision, SetAspect(operation="aspect", aspect=aspect)
        )

    @server.tool()
    async def apply_beat_synced_camera(
        ctx: Context, project_id: UUID, revision: Timestamp, action: BeatCamera
    ) -> CameraReceipt:
        """Place restrained and spaced camera accents from source beats, transients, or activity."""
        return await edit(ctx, project_id, revision, action)

    @server.tool()
    async def preview_camera(
        ctx: Context, project_id: UUID, revision: Timestamp, mode: Mode = "eco"
    ) -> ExportStatus:
        """Queue a reduced-resolution compositor preview. Poll get_export_status for playback."""
        return await api(ctx).request(
            ExportStatus,
            "POST",
            f"/{project_id}/camera/preview",
            json={"revision": revision, "mode": mode},
        )

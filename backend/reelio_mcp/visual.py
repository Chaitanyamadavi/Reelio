from collections.abc import Callable
from pathlib import Path
from uuid import UUID

import anyio
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import BaseModel

from reelio_api.visual import (
    AutoGrade,
    BackgroundEdit,
    CatalogEntry,
    DeleteEffect,
    DepthEdit,
    GradeEdit,
    LutEdit,
    LutReceipt,
    MaskEdit,
    PresetEdit,
    SegmentStatus,
    SetEffect,
    VideoBackgroundEdit,
    VisualEdit,
)
from reelio_core.cut import TimelineState
from reelio_core.schema import Colour, Duration, Timestamp
from reelio_core.visual import MAX_LUT_BYTES
from reelio_core.visual_models import (
    BackgroundPreset,
    ColorControls,
    ColorPreset,
    Digest,
    ElementDepth,
    Unit,
    VideoBackground,
    VisualEffect,
    VisualMask,
    VisualPreset,
)
from reelio_render.control import Mode
from reelio_render.jobs import ExportStatus
from reelio_render.visual_analysis import VisualAnalysis

from .client import ReelioClient, open_authorized_media


class VisualReceipt(BaseModel):
    background: VideoBackground | None = None
    revision: int
    grade_count: int
    effect_count: int
    mask_count: int
    behind_count: int
    effect_id: UUID | None = None


def register_visual_tools(
    server: FastMCP, api: Callable[[Context], ReelioClient]
) -> None:
    async def change(ctx, project_id, revision, edit: VisualEdit) -> VisualReceipt:
        state = await api(ctx).request(
            TimelineState,
            "POST",
            f"/{project_id}/visual/edits",
            json={
                "revision": revision,
                "edit": edit.model_dump(
                    mode="json", exclude_unset=isinstance(edit, VideoBackgroundEdit)
                ),
            },
            deadline=50,
            timeout=48,
        )
        visual = state.timeline.visual
        return VisualReceipt(
            background=state.timeline.background,
            revision=state.revision,
            grade_count=len(visual.grades) if visual else 0,
            effect_count=len(visual.effects) if visual else 0,
            mask_count=len(visual.masks) if visual else 0,
            behind_count=len(visual.behind) if visual else 0,
            effect_id=(
                edit.effect.id
                if isinstance(edit, SetEffect)
                else edit.effect_id
                if isinstance(edit, DeleteEffect)
                else None
            ),
        )

    @server.tool()
    async def set_video_background(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        preset: BackgroundPreset | None = None,
        settings: VideoBackground | None = None,
        remove: bool = False,
    ) -> VisualReceipt:
        """Apply a portrait preset, patch supplied settings, or remove with remove=true. Use project assets only. Positions are 0–1, blur 0–100, border and radius fractions of canvas width."""
        return await change(
            ctx,
            project_id,
            revision,
            VideoBackgroundEdit(
                operation="video_background",
                preset=preset,
                settings=settings,
                remove=remove,
            ),
        )

    @server.tool()
    async def analyze_visuals(
        ctx: Context, project_id: UUID, clip_id: UUID, mode: Mode = "eco"
    ) -> VisualAnalysis:
        """Read local colour, exposure, and clipping measurements from sampled source frames."""
        return await api(ctx).request(
            VisualAnalysis,
            "GET",
            f"/{project_id}/visual/analysis/{clip_id}",
            params={"mode": mode},
            deadline=50,
            timeout=48,
        )

    @server.tool()
    async def auto_color_correct(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        clip_id: UUID,
        mode: Mode = "eco",
    ) -> VisualReceipt:
        """Apply one conservative colour correction to an entire clip in an undoable edit."""
        return await change(
            ctx,
            project_id,
            revision,
            AutoGrade(operation="auto_correct", clip_id=clip_id, mode=mode),
        )

    @server.tool()
    async def list_color_presets(ctx: Context) -> list[CatalogEntry]:
        """List original grades with editable control values."""
        return await api(ctx).request(
            list[CatalogEntry], "GET", "/api/visual/colors", base=""
        )

    @server.tool()
    async def apply_color_grade(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        clip_id: UUID | None = None,
        controls: ColorControls | None = None,
        preset: ColorPreset | None = None,
        intensity: Unit = 1,
    ) -> VisualReceipt:
        """Apply manual or preset colour controls. Omit clip_id for a project-wide grade."""
        return await change(
            ctx,
            project_id,
            revision,
            GradeEdit(
                operation="grade",
                clip_id=clip_id,
                controls=controls,
                preset=preset,
                intensity=intensity,
            ),
        )

    @server.tool()
    async def import_lut(
        ctx: Context, project_id: UUID, source_path: str
    ) -> LutReceipt:
        """Validate and copy a .cube LUT from an authorized local import directory."""
        if Path(source_path).suffix.lower() != ".cube":
            raise ToolError("Choose a .cube LUT file.")
        client = api(ctx)
        with open_authorized_media(source_path, client.media_roots) as stream:
            data = await anyio.to_thread.run_sync(stream.read, MAX_LUT_BYTES + 1)
        if len(data) > MAX_LUT_BYTES:
            raise ToolError("A .cube file must be at most 3 MiB.")
        return await client.request(
            LutReceipt,
            "POST",
            f"/{project_id}/visual/luts",
            content=data,
            headers={"Content-Type": "application/octet-stream"},
        )

    @server.tool()
    async def apply_lut(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        digest: Digest | None,
        clip_id: UUID | None = None,
        intensity: Unit = 1,
    ) -> VisualReceipt:
        """Apply or clear a previously imported .cube LUT for a clip or project."""
        return await change(
            ctx,
            project_id,
            revision,
            LutEdit(
                operation="lut",
                clip_id=clip_id,
                digest=digest,
                intensity=intensity,
            ),
        )

    @server.tool()
    async def add_visual_effect(
        ctx: Context, project_id: UUID, revision: Timestamp, effect: VisualEffect
    ) -> VisualReceipt:
        """Add a timed picture effect with source-relative microseconds and optional keyframes."""
        return await change(
            ctx, project_id, revision, SetEffect(operation="add_effect", effect=effect)
        )

    @server.tool()
    async def edit_visual_effect(
        ctx: Context, project_id: UUID, revision: Timestamp, effect: VisualEffect
    ) -> VisualReceipt:
        """Replace an existing visual effect using its ID."""
        return await change(
            ctx, project_id, revision, SetEffect(operation="edit_effect", effect=effect)
        )

    @server.tool()
    async def delete_visual_effect(
        ctx: Context, project_id: UUID, revision: Timestamp, effect_id: UUID
    ) -> VisualReceipt:
        """Delete an effect as an undoable timeline edit."""
        return await change(
            ctx,
            project_id,
            revision,
            DeleteEffect(operation="delete_effect", effect_id=effect_id),
        )

    @server.tool()
    async def list_visual_presets(ctx: Context) -> list[CatalogEntry]:
        """List deterministic recipes for grading, effects, and depth."""
        return await api(ctx).request(
            list[CatalogEntry], "GET", "/api/visual/presets", base=""
        )

    @server.tool()
    async def apply_visual_preset(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        clip_id: UUID,
        preset: VisualPreset,
        intensity: Unit = 0.45,
        mask: VisualMask | None = None,
        element: ElementDepth | None = None,
        duration_us: Duration | None = None,
    ) -> VisualReceipt:
        """Apply a recipe in one revision. The depth recipe requires a graphics element and mask."""
        return await change(
            ctx,
            project_id,
            revision,
            PresetEdit(
                operation="preset",
                preset=preset,
                clip_id=clip_id,
                intensity=intensity,
                mask=mask,
                element=element,
                duration_us=duration_us,
            ),
        )

    @server.tool()
    async def segment_subject(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        mask: VisualMask,
        mode: Mode = "eco",
    ) -> SegmentStatus:
        """Queue local mask generation for validation and cached reuse. Person weights must already be installed."""
        return await api(ctx).request(
            SegmentStatus,
            "POST",
            f"/{project_id}/visual/segmentation",
            json={
                "revision": revision,
                "mode": mode,
                "mask": mask.model_dump(mode="json"),
            },
        )

    @server.tool()
    async def get_segmentation_status(
        ctx: Context, project_id: UUID, job_id: UUID
    ) -> SegmentStatus:
        """Read status, confidence misses and cache reuse for a local segmentation job."""
        return await api(ctx).request(
            SegmentStatus, "GET", f"/{project_id}/visual/segmentation/{job_id}"
        )

    @server.tool()
    async def cancel_segmentation(
        ctx: Context, project_id: UUID, job_id: UUID
    ) -> SegmentStatus:
        """Cancel a local segmentation job and release its heavy-work slot."""
        return await api(ctx).request(
            SegmentStatus, "POST", f"/{project_id}/visual/segmentation/{job_id}/cancel"
        )

    @server.tool()
    async def configure_mask(
        ctx: Context, project_id: UUID, revision: Timestamp, mask: VisualMask
    ) -> VisualReceipt:
        """Save an editable geometric or person foreground mask on a source clip."""
        return await change(
            ctx, project_id, revision, MaskEdit(operation="mask", mask=mask)
        )

    @server.tool()
    async def replace_background(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        clip_id: UUID,
        color: Colour | None = None,
        image_id: UUID | None = None,
    ) -> VisualReceipt:
        """Replace a masked background with a colour or an imported still. Omit both to clear it."""
        return await change(
            ctx,
            project_id,
            revision,
            BackgroundEdit(
                operation="background",
                clip_id=clip_id,
                color=color,
                image_id=image_id,
            ),
        )

    @server.tool()
    async def set_element_depth(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        element: ElementDepth,
        behind: bool = True,
    ) -> VisualReceipt:
        """Place a text or motion element before or behind the masked subject."""
        return await change(
            ctx,
            project_id,
            revision,
            DepthEdit(
                operation="depth",
                element=element,
                behind=behind,
            ),
        )

    @server.tool()
    async def preview_visual(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        mode: Mode = "eco",
        baseline: bool = False,
    ) -> ExportStatus:
        """Render a reduced-resolution preview of the specified revision. Baseline disables visual processing."""
        return await api(ctx).request(
            ExportStatus,
            "POST",
            f"/{project_id}/visual/preview",
            json={"revision": revision, "mode": mode, "baseline": baseline},
        )

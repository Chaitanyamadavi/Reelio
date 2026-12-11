from collections.abc import Callable
from uuid import UUID

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from reelio_api.scene import Receipt, SceneCatalog, ScenePage, ScenePlanning
from reelio_core.capture import CaptureKind, CaptureStatus
from reelio_core.scene import (
    ApplySkill,
    ApplyTemplate,
    BuildBoard,
    LayerLayout,
    LayerTarget,
    PutLayer,
    PutScene,
    Reorder,
    SceneEdit,
    SceneTarget,
    SetBoard,
    SetBrand,
)
from reelio_core.scene_models import (
    Brand,
    Layer,
    Scene,
    SceneSkill,
    Storyboard,
    Template,
    TemplateOptions,
)
from reelio_core.schema import Timestamp
from reelio_render.control import Mode
from reelio_render.jobs import ExportStatus

from .client import ReelioClient


def register_scene_tools(
    server: FastMCP, api: Callable[[Context], ReelioClient]
) -> None:
    async def mutate(
        ctx, project_id, revision, edit: SceneEdit | tuple[SceneEdit, ...]
    ) -> Receipt:
        encoded = (
            [item.model_dump(mode="json") for item in edit]
            if isinstance(edit, tuple)
            else edit.model_dump(mode="json")
        )
        return await api(ctx).request(
            Receipt,
            "POST",
            f"/{project_id}/scenes/edits",
            json={"revision": revision, "edit": encoded},
        )

    @server.tool()
    async def list_scenes(
        ctx: Context, project_id: UUID, offset: int = 0, limit: int = 20
    ) -> ScenePage:
        """List a page of scene names, IDs, times and layer counts."""
        return await api(ctx).request(
            ScenePage,
            "GET",
            f"/{project_id}/scenes",
            params={"offset": offset, "limit": limit},
        )

    @server.tool()
    async def get_scene(ctx: Context, project_id: UUID, scene_id: UUID) -> Scene:
        """Read one editable scene and its layer definitions."""
        return await api(ctx).request(Scene, "GET", f"/{project_id}/scenes/{scene_id}")

    @server.tool()
    async def create_scene(
        ctx: Context, project_id: UUID, revision: Timestamp, scene: Scene
    ) -> Receipt:
        """Create an empty or composed scene at its specified timeline time."""
        return await mutate(
            ctx, project_id, revision, PutScene(operation="create", scene=scene)
        )

    @server.tool()
    async def edit_scene(
        ctx: Context, project_id: UUID, revision: Timestamp, scene: Scene
    ) -> Receipt:
        """Replace one scene definition using the same scene ID."""
        return await mutate(
            ctx, project_id, revision, PutScene(operation="edit", scene=scene)
        )

    @server.tool()
    async def delete_scene(
        ctx: Context, project_id: UUID, revision: Timestamp, scene_id: UUID
    ) -> Receipt:
        """Remove one scene and leave other placements intact."""
        return await mutate(
            ctx,
            project_id,
            revision,
            SceneTarget(operation="delete", scene_id=scene_id),
        )

    @server.tool()
    async def duplicate_scene(
        ctx: Context, project_id: UUID, revision: Timestamp, scene_id: UUID
    ) -> Receipt:
        """Copy a scene to the end of the timeline."""
        return await mutate(
            ctx,
            project_id,
            revision,
            SceneTarget(operation="duplicate", scene_id=scene_id),
        )

    @server.tool()
    async def reorder_scenes(
        ctx: Context, project_id: UUID, revision: Timestamp, scene_ids: tuple[UUID, ...]
    ) -> Receipt:
        """Set the scene order and pack scenes starting at the earliest scene time."""
        return await mutate(
            ctx, project_id, revision, Reorder(operation="reorder", scene_ids=scene_ids)
        )

    @server.tool()
    async def add_scene_layer(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        scene_id: UUID,
        layer: Layer,
    ) -> Receipt:
        """Add an editable layer above the existing layers."""
        return await mutate(
            ctx,
            project_id,
            revision,
            PutLayer(operation="add_layer", scene_id=scene_id, layer=layer),
        )

    @server.tool()
    async def edit_scene_layer(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        scene_id: UUID,
        layer: Layer,
    ) -> Receipt:
        """Edit an existing layer by ID, including source trim, transforms and keyframes."""
        return await mutate(
            ctx,
            project_id,
            revision,
            PutLayer(operation="edit_layer", scene_id=scene_id, layer=layer),
        )

    @server.tool()
    async def delete_scene_layer(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        scene_id: UUID,
        layer_id: UUID,
    ) -> Receipt:
        """Remove one layer while retaining the source asset."""
        return await mutate(
            ctx,
            project_id,
            revision,
            LayerTarget(operation="delete_layer", scene_id=scene_id, layer_id=layer_id),
        )

    @server.tool()
    async def edit_scene_batch(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        edits: tuple[SceneEdit, ...],
    ) -> Receipt:
        """Apply scene splits, timing, grouping, alignment, ordering or other edits in one undo step."""
        return await mutate(ctx, project_id, revision, edits)

    @server.tool()
    async def layout_scene_layers(
        ctx: Context, project_id: UUID, revision: Timestamp, edit: LayerLayout
    ) -> Receipt:
        """Group layers or arrange their anchors on an axis."""
        return await mutate(ctx, project_id, revision, edit)

    @server.tool()
    async def list_scene_templates(ctx: Context) -> SceneCatalog:
        """List template and scene skill identifiers."""
        return await api(ctx).request(SceneCatalog, "GET", "/api/scenes", base="")

    @server.tool()
    async def apply_scene_template(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        template: Template,
        options: TemplateOptions,
        start_us: Timestamp | None = None,
    ) -> Receipt:
        """Construct editable layers from a reusable scene template."""
        return await mutate(
            ctx,
            project_id,
            revision,
            ApplyTemplate(
                operation="template",
                template=template,
                options=options,
                start_us=start_us,
            ),
        )

    @server.tool()
    async def set_brand_settings(
        ctx: Context, project_id: UUID, revision: Timestamp, brand: Brand
    ) -> Receipt:
        """Set project palette, installed font, logo and frame styling."""
        return await mutate(
            ctx, project_id, revision, SetBrand(operation="brand", brand=brand)
        )

    @server.tool()
    async def get_scene_planning(ctx: Context, project_id: UUID) -> ScenePlanning:
        """Read the project's editable brand and storyboard settings."""
        return await api(ctx).request(
            ScenePlanning, "GET", f"/{project_id}/scenes/planning"
        )

    @server.tool()
    async def create_device_mockup(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        scene_id: UUID,
        layer: Layer,
    ) -> Receipt:
        """Add a device mockup layer with optional imported screen media."""
        if layer.kind != "device":
            raise ToolError("Choose a device layer for a mockup.")
        return await mutate(
            ctx,
            project_id,
            revision,
            PutLayer(operation="add_layer", scene_id=scene_id, layer=layer),
        )

    @server.tool()
    async def create_storyboard(
        ctx: Context, project_id: UUID, revision: Timestamp, storyboard: Storyboard
    ) -> Receipt:
        """Save a structured storyboard for manual editing or scene generation."""
        return await mutate(
            ctx,
            project_id,
            revision,
            SetBoard(operation="storyboard", storyboard=storyboard),
        )

    @server.tool()
    async def edit_storyboard(
        ctx: Context, project_id: UUID, revision: Timestamp, storyboard: Storyboard
    ) -> Receipt:
        """Save an updated structured storyboard against the current revision."""
        return await mutate(
            ctx,
            project_id,
            revision,
            SetBoard(operation="storyboard", storyboard=storyboard),
        )

    @server.tool()
    async def build_scenes_from_storyboard(
        ctx: Context, project_id: UUID, revision: Timestamp, replace: bool = False
    ) -> Receipt:
        """Build the saved storyboard as an undoable set of scenes."""
        return await mutate(
            ctx,
            project_id,
            revision,
            BuildBoard(operation="build_storyboard", replace=replace),
        )

    @server.tool()
    async def apply_scene_skill(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        skill: SceneSkill,
        options: TemplateOptions,
    ) -> Receipt:
        """Construct an editable storyboard and its scenes in one revision."""
        return await mutate(
            ctx,
            project_id,
            revision,
            ApplySkill(operation="skill", skill=skill, options=options),
        )

    @server.tool()
    async def preview_scene(
        ctx: Context,
        project_id: UUID,
        revision: Timestamp,
        scene_id: UUID | None = None,
        mode: Mode = "eco",
    ) -> ExportStatus:
        """Render a lower-resolution scene or project revision. Check export status for playback."""
        return await api(ctx).request(
            ExportStatus,
            "POST",
            f"/{project_id}/scenes/preview",
            json={
                "revision": revision,
                "scene_id": str(scene_id) if scene_id else None,
                "mode": mode,
            },
        )

    async def start(ctx, project_id, approval_id, kind: CaptureKind) -> CaptureStatus:
        return await api(ctx).request(
            CaptureStatus,
            "POST",
            f"/{project_id}/scenes/capture",
            json={"approval_id": str(approval_id), "kind": kind},
        )

    @server.tool()
    async def analyze_website_brand(
        ctx: Context, project_id: UUID, approval_id: UUID
    ) -> CaptureStatus:
        """Start user-approved website colour and font-family sampling."""
        return await start(ctx, project_id, approval_id, "brand")

    @server.tool()
    async def capture_website(
        ctx: Context, project_id: UUID, approval_id: UUID
    ) -> CaptureStatus:
        """Start the exact website screenshot plan approved in the Reelio editor."""
        return await start(ctx, project_id, approval_id, "screenshot")

    @server.tool()
    async def capture_website_element(
        ctx: Context, project_id: UUID, approval_id: UUID
    ) -> CaptureStatus:
        """Start user-approved element capture using the selector in the approved plan."""
        return await start(ctx, project_id, approval_id, "element")

    @server.tool()
    async def record_browser_interactions(
        ctx: Context, project_id: UUID, approval_id: UUID
    ) -> CaptureStatus:
        """Record the approved, declarative browser interactions to local project media."""
        return await start(ctx, project_id, approval_id, "record")

    @server.tool()
    async def get_capture_status(
        ctx: Context, project_id: UUID, job_id: UUID
    ) -> CaptureStatus:
        """Read capture progress, local asset IDs and candidate brand settings."""
        return await api(ctx).request(
            CaptureStatus, "GET", f"/{project_id}/scenes/capture/{job_id}"
        )

    @server.tool()
    async def cancel_website_capture(
        ctx: Context, project_id: UUID, job_id: UUID
    ) -> CaptureStatus:
        """Cancel a queued or active capture and reclaim its temporary files."""
        return await api(ctx).request(
            CaptureStatus, "DELETE", f"/{project_id}/scenes/capture/{job_id}"
        )

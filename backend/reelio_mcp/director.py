from base64 import b64decode
from collections.abc import Callable
from typing import Literal
from uuid import UUID

from mcp.server.fastmcp import Context, FastMCP, Image

from reelio_api.director import (
    CreateProfile,
    Grant,
    Indices,
    PlanInput,
    PlanInstall,
    ProfileUpdate,
    Token,
)
from reelio_core.schema import SchemaV1, Timestamp
from reelio_director.catalog import SkillRequirements, SkillSummary
from reelio_director.models import (
    Compatibility,
    CreativeBrief,
    Feedback,
    Profile,
    ProjectContext,
    Reference,
    ReferenceRequest,
    Report,
    StyleComparison,
    Workflow,
)
from reelio_director.plans import Plan, Recipe, Validation
from reelio_director.sessions import Session, SessionItem, State

from .client import ReelioClient
from .clipping import Limit, Offset


class Connection(SchemaV1):
    status: Literal["ok"]


def register_director_tools(
    server: FastMCP, api: Callable[[Context], ReelioClient]
) -> None:
    async def call(
        ctx,
        result,
        method,
        project,
        route,
        *,
        session=None,
        body=None,
        params=None,
        deadline=10,
    ):
        if project is None:
            base = "/api/director"
        else:
            base = f"/api/projects/{project}/director"
        if session is not None:
            base += f"/sessions/{session}"
        options = {}
        if body is not None:
            options["json"] = (
                body.model_dump(mode="json") if hasattr(body, "model_dump") else body
            )
        if params is not None:
            options["params"] = params
        return await api(ctx).request(
            result, method, route, base=base, deadline=deadline, **options
        )

    @server.tool()
    async def create_director_session(
        ctx: Context, project_id: UUID, brief: CreativeBrief
    ) -> Session:
        """Save a project-scoped creative brief. External reasoning stays in your agent."""
        return await call(ctx, Session, "POST", project_id, "/sessions", body=brief)

    @server.tool()
    async def list_director_sessions(
        ctx: Context, project_id: UUID, offset: Offset = 0, limit: Limit = 20
    ) -> tuple[SessionItem, ...]:
        """Find saved or interrupted sessions for the selected project."""
        return await call(
            ctx,
            tuple[SessionItem, ...],
            "GET",
            project_id,
            "/sessions",
            params={"offset": offset, "limit": limit},
        )

    @server.tool()
    async def get_director_session(
        ctx: Context, project_id: UUID, session_id: UUID
    ) -> Session:
        """Retrieve plan versions, approvals, feedback and preview metadata. Prefer get_plan_status for polling."""
        return await call(ctx, Session, "GET", project_id, "", session=session_id)

    @server.tool()
    async def update_creative_brief(
        ctx: Context,
        project_id: UUID,
        session_id: UUID,
        revision: Timestamp,
        brief: CreativeBrief,
    ) -> Session:
        """Save a revised brief against its current Director session revision."""
        return await call(
            ctx,
            Session,
            "PUT",
            project_id,
            "/brief",
            session=session_id,
            body={"revision": revision, "brief": brief.model_dump(mode="json")},
        )

    @server.tool()
    async def get_project_context(
        ctx: Context,
        project_id: UUID,
        session_id: UUID,
        offset: Offset = 0,
        limit: Limit = 15,
    ) -> ProjectContext:
        """Read compact, paginated asset metadata, relevant analysis IDs and plan progress for this project."""
        return await call(
            ctx,
            ProjectContext,
            "GET",
            project_id,
            "/context",
            session=session_id,
            params={"offset": offset, "limit": limit},
        )

    @server.tool()
    async def list_director_skills(ctx: Context) -> tuple[SkillSummary, ...]:
        """List high-level local workflows. Retrieve only the selected skill's requirements next."""
        return await call(ctx, tuple[SkillSummary, ...], "GET", None, "/skills")

    @server.tool()
    async def get_skill_requirements(
        ctx: Context, skill: Workflow
    ) -> SkillRequirements:
        """Read the inputs, capabilities, resource costs and validation rules for one skill."""
        return await call(ctx, SkillRequirements, "GET", None, f"/skills/{skill}")

    @server.tool()
    async def analyze_reference_style(
        ctx: Context, project_id: UUID, reference: ReferenceRequest
    ) -> Reference:
        """Sample an authorized imported video locally. Poll get_reference_analysis for aggregate measurements."""
        return await call(
            ctx, Reference, "POST", project_id, "/references", body=reference
        )

    @server.tool()
    async def get_reference_analysis(
        ctx: Context, project_id: UUID, reference_id: UUID
    ) -> Reference:
        """Retrieve reference progress, measured properties and documented estimates."""
        return await call(
            ctx, Reference, "GET", project_id, f"/references/{reference_id}"
        )

    @server.tool()
    async def create_style_profile(ctx: Context, source: CreateProfile) -> Profile:
        """Save a manual, imported or reference-derived style profile to the local library."""
        return await call(ctx, Profile, "POST", None, "/profiles", body=source)

    @server.tool()
    async def list_style_profiles(
        ctx: Context, offset: Offset = 0, limit: Limit = 15
    ) -> tuple[Profile, ...]:
        """Read a page of reusable local style profiles."""
        return await call(
            ctx,
            tuple[Profile, ...],
            "GET",
            None,
            "/profiles",
            params={"offset": offset, "limit": limit},
        )

    @server.tool()
    async def edit_style_profile(
        ctx: Context, profile_id: UUID, update: ProfileUpdate
    ) -> Profile:
        """Replace editable parameters using the saved profile revision."""
        return await call(
            ctx, Profile, "PUT", None, f"/profiles/{profile_id}", body=update
        )

    @server.tool()
    async def apply_style_profile(
        ctx: Context,
        project_id: UUID,
        session_id: UUID,
        profile_id: UUID,
        revision: Timestamp,
        preview: bool = True,
        export: bool = False,
    ) -> Session:
        """Install a reference-guided plan using the saved style. It remains a draft pending execution and approval."""
        recipe = Recipe(
            workflow="reference-guided",
            profile_id=profile_id,
            preview=preview,
            export=export,
        )
        return await call(
            ctx,
            Session,
            "PUT",
            project_id,
            "/plan",
            session=session_id,
            body=PlanInstall(recipe=recipe, revision=revision),
        )

    @server.tool()
    async def create_editing_plan(
        ctx: Context, project_id: UUID, session_id: UUID, request: PlanInstall
    ) -> Session:
        """Validate and save a typed plan or build one from a deterministic production recipe."""
        return await call(
            ctx, Session, "PUT", project_id, "/plan", session=session_id, body=request
        )

    @server.tool()
    async def validate_editing_plan(
        ctx: Context, project_id: UUID, session_id: UUID, request: PlanInput
    ) -> Validation:
        """Validate project ownership, revision, dependencies, assets, timing and rendering requirements."""
        return await call(
            ctx,
            Validation,
            "POST",
            project_id,
            "/validate",
            session=session_id,
            body=request,
        )

    @server.tool()
    async def dry_run_editing_plan(
        ctx: Context, project_id: UUID, session_id: UUID, request: PlanInput
    ) -> Validation:
        """Simulate timeline changes in memory and report duration, warnings and approvals without starting jobs."""
        return await call(
            ctx,
            Validation,
            "POST",
            project_id,
            "/dry-run",
            session=session_id,
            body=request,
        )

    @server.tool()
    async def execute_editing_plan(
        ctx: Context, project_id: UUID, session_id: UUID, plan_id: UUID
    ) -> State:
        """Queue the current saved plan. The worker pauses at every required approval."""
        return await call(
            ctx,
            State,
            "POST",
            project_id,
            "/execute",
            session=session_id,
            body={"plan_id": str(plan_id)},
        )

    @server.tool()
    async def get_plan_status(
        ctx: Context, project_id: UUID, session_id: UUID
    ) -> State:
        """Poll compact stage receipts, render IDs, approvals and partial failures."""
        return await call(
            ctx,
            State,
            "GET",
            project_id,
            "/status",
            session=session_id,
            params={"reports": "false"},
        )

    @server.tool()
    async def cancel_editing_plan(
        ctx: Context, project_id: UUID, session_id: UUID
    ) -> State:
        """Request cancellation. Successful stage receipts, edits and renders remain available."""
        return await call(ctx, State, "POST", project_id, "/cancel", session=session_id)

    @server.tool()
    async def resume_editing_plan(
        ctx: Context, project_id: UUID, session_id: UUID, plan_id: UUID
    ) -> State:
        """Continue the current approved, cancelled, failed or interrupted plan from its durable receipts."""
        return await call(
            ctx,
            State,
            "POST",
            project_id,
            "/resume",
            session=session_id,
            body={"plan_id": str(plan_id)},
        )

    @server.tool()
    async def revise_editing_plan(
        ctx: Context,
        project_id: UUID,
        session_id: UUID,
        revision: Timestamp,
        plan: Plan,
        feedback: Feedback,
    ) -> Session:
        """Save a new validated plan against the current timeline and retain earlier plans and previews."""
        return await call(
            ctx,
            Session,
            "PUT",
            project_id,
            "/plan",
            session=session_id,
            body=PlanInstall(revision=revision, plan=plan, feedback=feedback),
        )

    @server.tool()
    async def approve_plan_stage(
        ctx: Context, project_id: UUID, session_id: UUID, stage_id: UUID, token: Token
    ) -> State:
        """Consume a one-time approval supplied by the user from Reelio for this stage."""
        return await call(
            ctx,
            State,
            "POST",
            project_id,
            f"/stages/{stage_id}/approve",
            session=session_id,
            body=Grant(token=token),
        )

    @server.tool()
    async def inspect_preview(
        ctx: Context, project_id: UUID, session_id: UUID, render_id: UUID
    ) -> Report:
        """Inspect video and audio streams, bounded samples and preflight findings. Images remain local."""
        return await call(
            ctx,
            Report,
            "POST",
            project_id,
            f"/renders/{render_id}/inspect",
            session=session_id,
            deadline=120,
        )

    @server.tool()
    async def get_quality_report(
        ctx: Context, project_id: UUID, session_id: UUID, render_id: UUID
    ) -> Report:
        """Retrieve the measured technical report and available frame timestamps. This tool reads no images."""
        return await call(
            ctx,
            Report,
            "GET",
            project_id,
            f"/renders/{render_id}/report",
            session=session_id,
        )

    @server.tool(structured_output=False)
    async def request_preview_frames(
        ctx: Context,
        project_id: UUID,
        session_id: UUID,
        render_id: UUID,
        indices: Indices,
        token: Token,
    ) -> list[Image]:
        """Send exactly the selected JPEG samples after the user approves them in the editor. The token is single-use."""
        frames = await call(
            ctx,
            tuple[str, ...],
            "POST",
            project_id,
            f"/renders/{render_id}/frames/share",
            session=session_id,
            body={"indices": indices, "token": token},
        )
        return [
            Image(data=b64decode(frame, validate=True), format="jpeg")
            for frame in frames
        ]

    @server.tool()
    async def finalize_director_session(
        ctx: Context, project_id: UUID, session_id: UUID, revision: Timestamp
    ) -> State:
        """Mark a successfully completed plan final after the user has reviewed its result."""
        return await call(
            ctx,
            State,
            "POST",
            project_id,
            "/finalize",
            session=session_id,
            body={"revision": revision},
        )

    @server.tool()
    async def get_style_compatibility(ctx: Context, profile_id: UUID) -> Compatibility:
        """Read supported, approximate and unavailable characteristics for one profile."""
        return await call(
            ctx, Compatibility, "GET", None, f"/profiles/{profile_id}/compatibility"
        )

    @server.tool()
    async def compare_reference_style(
        ctx: Context, project_id: UUID, session_id: UUID, render_id: UUID
    ) -> StyleComparison:
        """Compare measured reference characteristics with an inspected local render. No preview images are sent."""
        return await call(
            ctx,
            StyleComparison,
            "GET",
            project_id,
            f"/renders/{render_id}/comparison",
            session=session_id,
        )

    @server.tool()
    async def check_reelio_connection(ctx: Context) -> Connection:
        """Verify that this stdio session can reach the local FastAPI service."""
        return await api(ctx).request(Connection, "GET", "/health", base="/api")

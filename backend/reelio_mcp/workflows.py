from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from mcp.server.fastmcp import Context, FastMCP
from pydantic import Field

from reelio_workflow.models import Command, Event, Run, Summary, Workflow
from reelio_workflow.production import ProductionRequest

from .client import ReelioClient

Cursor = Annotated[int, Field(ge=0, le=2**53 - 1)]


def register_workflow_tools(server: FastMCP, api: Callable[[Context], ReelioClient]):
    @server.tool()
    async def start_workflow(ctx: Context, project_id: UUID, workflow: Workflow) -> Run:
        """Submit an immutable DAG at a timeline revision. Reuse request_id on retry. Import an existing asset or staged upload, analyze, select, edit, render preview, export. For model tasks choose a capability and prompt, optionally pin a configured profile ID, never send a key. Model tasks, edits and final exports require editor approval."""
        return await api(ctx).request(
            Run,
            "POST",
            f"/{project_id}/workflows",
            json=workflow.model_dump(mode="json"),
        )

    @server.tool()
    async def start_production(
        ctx: Context, project_id: UUID, request: ProductionRequest
    ) -> Run:
        """Delegate a brief and ordered video IDs on an empty timeline or one unedited selected clip. Plan mode stops after validation. Review model requests, edits and exports in the local editor. Inspect receipts via get_workflow."""
        return await api(ctx).request(
            Run,
            "POST",
            f"/{project_id}/workflows/production",
            json=request.model_dump(mode="json"),
        )

    @server.tool()
    async def list_workflows(
        ctx: Context, project_id: UUID, offset: Cursor = 0
    ) -> list[Summary]:
        """List up to 50 recent project workflows, newest first."""
        return await api(ctx).request(
            list[Summary], "GET", f"/{project_id}/workflows", params={"offset": offset}
        )

    @server.tool()
    async def get_workflow(ctx: Context, project_id: UUID, run_id: UUID) -> Run:
        """Read execution state, task attempts, approvals and completed artifacts."""
        return await api(ctx).request(Run, "GET", f"/{project_id}/workflows/{run_id}")

    @server.tool()
    async def control_workflow(
        ctx: Context, project_id: UUID, run_id: UUID, command: Command
    ) -> Run:
        """Pause after active tasks, resume unfinished work or cancel. This cannot approve a task."""
        return await api(ctx).request(
            Run, "POST", f"/{project_id}/workflows/{run_id}/control/{command}"
        )

    @server.tool()
    async def get_workflow_events(
        ctx: Context, project_id: UUID, run_id: UUID, after: Cursor = 0
    ) -> list[Event]:
        """Read up to 100 ordered execution log events after a cursor."""
        return await api(ctx).request(
            list[Event],
            "GET",
            f"/{project_id}/workflows/{run_id}/events",
            params={"after": after},
        )

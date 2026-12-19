import asyncio
from time import monotonic
from typing import Annotated
from uuid import UUID

from anyio import to_thread
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse

from reelio_core.errors import ExportNotFound
from reelio_gateway.models import Approval, Completion, Generated, Plan
from reelio_intelligence.models import MediaRequest, Results, Search
from reelio_intelligence.ranking import search
from reelio_workflow.executors import Engines, video_path
from reelio_workflow.models import (
    Command,
    Event,
    ImportVideo,
    Run,
    Summary,
    Task,
    TaskId,
    Video,
    Workflow,
)
from reelio_workflow.production import ProductionRequest, production_tasks
from reelio_workflow.scheduler import Scheduler

from .clipping_uploads import finish_upload
from .security import editor_request
from .typography import transcriptions

router = APIRouter(prefix="/api/projects/{project_id}/workflows", tags=["workflows"])


def create_scheduler(store, exports, gateway, app, director):
    from .delegation import Delegation

    delegate = Delegation(app, store, director)
    return Scheduler(
        store, Engines(store, exports, transcriptions, finish_upload, gateway, delegate)
    )


def scheduler(request: Request):
    return request.app.state.workflows


Jobs = Annotated[Scheduler, Depends(scheduler)]
Cursor = Annotated[int, Query(ge=0, le=2**53 - 1)]


@router.post("", status_code=202)
def start(project_id: UUID, body: Workflow, jobs: Jobs) -> Run:
    return jobs.start(project_id, body)


@router.post("/media", status_code=202)
def analyze_media(project_id: UUID, body: MediaRequest, jobs: Jobs) -> Run:
    label = "Index video" if body.action.kind == "media_index" else "Transcribe clip"
    return jobs.start(
        project_id,
        Workflow(
            name=label,
            revision=body.revision,
            request_id=body.request_id,
            tasks=(
                Task(id="source", action=ImportVideo(asset_id=body.asset_id)),
                Task(
                    id="analysis",
                    needs=("source",),
                    action=body.action,
                    timeout_s=86400,
                ),
            ),
        ),
    )


@router.post("/media/search")
def search_media(project_id: UUID, body: Search, jobs: Jobs) -> Results:
    return search(jobs.store, project_id, body)


@router.post("/production", status_code=202)
def produce(project_id: UUID, body: ProductionRequest, jobs: Jobs) -> Run:
    return jobs.start(
        project_id,
        Workflow(
            name="AI Director",
            request_id=body.request_id,
            revision=body.revision,
            production=body.production,
            tasks=production_tasks(body.production),
        ),
    )


@router.get("")
def recent(project_id: UUID, jobs: Jobs, offset: Cursor = 0) -> list[Summary]:
    return jobs.journal.recent(project_id, offset)


@router.get("/{run_id}")
def status(project_id: UUID, run_id: UUID, jobs: Jobs) -> Run:
    return jobs.journal.get(project_id, run_id)


@router.post("/{run_id}/control/{command}")
def control(project_id: UUID, run_id: UUID, command: Command, jobs: Jobs) -> Run:
    return jobs.control(project_id, run_id, command)


@router.post("/{run_id}/tasks/{task_id}/approve")
def approve(
    project_id: UUID,
    run_id: UUID,
    task_id: TaskId,
    jobs: Jobs,
    request: Request,
    body: Approval | None = None,
) -> Run:
    if not editor_request(request):
        raise HTTPException(403, "Approve this workflow task in the local editor.")
    run = jobs.journal.get(project_id, run_id)
    grant = None
    if any(t.id == task_id and t.action.kind == "model" for t in run.workflow.tasks):
        grant = request.app.state.gateway.authorize(run, task_id, body)
    return jobs.control(project_id, run_id, "approve", task_id, model_grant=grant)


@router.get("/{run_id}/tasks/{task_id}/destinations")
def destinations(
    project_id: UUID, run_id: UUID, task_id: TaskId, jobs: Jobs, request: Request
) -> Plan:
    run = jobs.journal.get(project_id, run_id)
    return request.app.state.gateway.plan(run, task_id)[0]


@router.get("/{run_id}/tasks/{task_id}/generated")
def generated(
    project_id: UUID, run_id: UUID, task_id: TaskId, jobs: Jobs, request: Request
) -> FileResponse:
    state = jobs.journal.get(project_id, run_id).tasks.get(task_id)
    if (
        not state
        or state.status != "succeeded"
        or not isinstance(state.artifact, Completion)
        or not isinstance(state.artifact.output, Generated)
    ):
        raise ExportNotFound("Generated media unavailable.")
    output = state.artifact.output
    path = request.app.state.gateway.file(project_id, output)
    return FileResponse(
        path, media_type=output.mime, filename="reelio." + output.mime.split("/")[1]
    )


@router.get("/{run_id}/tasks/{task_id}/video")
def video(project_id: UUID, run_id: UUID, task_id: TaskId, jobs: Jobs) -> FileResponse:
    state = jobs.journal.get(project_id, run_id).tasks.get(task_id)
    if (
        not state
        or state.status != "succeeded"
        or not isinstance(state.artifact, Video)
    ):
        raise ExportNotFound("Workflow video not found.")
    return FileResponse(
        video_path(jobs.store, project_id, state.artifact),
        media_type="video/mp4",
        filename=f"reelio-{state.artifact.kind}.mp4",
        content_disposition_type="inline",
    )


@router.get("/{run_id}/events")
def events(
    project_id: UUID, run_id: UUID, jobs: Jobs, after: Cursor = 0
) -> list[Event]:
    jobs.journal.get(project_id, run_id)
    return jobs.journal.events(project_id, run_id, after)


@router.get("/{run_id}/stream", response_class=StreamingResponse)
def stream(
    project_id: UUID,
    run_id: UUID,
    jobs: Jobs,
    after: Cursor = 0,
    last_event_id: Annotated[int | None, Header(ge=0, le=2**53 - 1)] = None,
):
    jobs.journal.get(project_id, run_id)

    async def feed():
        cursor = max(after, last_event_id or 0)
        idle = 0
        # Bound the connection so Uvicorn can drain it on a graceful restart,
        # even if a run waits indefinitely for hardware.
        deadline = monotonic() + 15
        while not jobs.closing and monotonic() < deadline:
            page = await to_thread.run_sync(
                jobs.journal.events, project_id, run_id, cursor
            )
            for event in page:
                cursor = event.cursor
                yield f"id: {cursor}\ndata: {event.model_dump_json()}\n\n"
            if page:
                idle = 0
                continue
            run = await to_thread.run_sync(jobs.journal.get, project_id, run_id)
            if cursor >= run.cursor and run.status not in (
                "running",
                "pausing",
                "cancelling",
            ):
                yield "event: idle\ndata: {}\n\n"
                return
            idle += 1
            if idle % 40 == 0:
                yield ": keep-alive\n\n"
            await asyncio.sleep(0.25)
        yield "event: reconnect\ndata: {}\n\n"

    return StreamingResponse(
        feed(), media_type="text/event-stream", headers={"Cache-Control": "no-store"}
    )

import asyncio
from time import monotonic
from typing import Annotated
from uuid import UUID

from anyio import to_thread
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse

from reelio_core.errors import ExportNotFound
from reelio_workflow.executors import Engines, video_path
from reelio_workflow.models import Command, Event, Run, Summary, TaskId, Video, Workflow
from reelio_workflow.scheduler import Scheduler

from .clipping_uploads import finish_upload
from .security import editor_request
from .typography import transcriptions

router = APIRouter(prefix="/api/projects/{project_id}/workflows", tags=["workflows"])


def create_scheduler(store, exports):
    return Scheduler(store, Engines(store, exports, transcriptions, finish_upload))


def scheduler(request: Request):
    return request.app.state.workflows


Jobs = Annotated[Scheduler, Depends(scheduler)]
Cursor = Annotated[int, Query(ge=0, le=2**53 - 1)]


@router.post("", status_code=202)
def start(project_id: UUID, body: Workflow, jobs: Jobs) -> Run:
    return jobs.start(project_id, body)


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
    project_id: UUID, run_id: UUID, task_id: TaskId, jobs: Jobs, request: Request
) -> Run:
    if not editor_request(request):
        raise HTTPException(403, "Approve this workflow task in the local editor.")
    return jobs.control(project_id, run_id, "approve", task_id)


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

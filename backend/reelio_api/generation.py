"""Storyboard submissions use the existing scheduler, journal, and project history."""

from uuid import UUID, uuid5

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import ValidationError

from reelio_core.cut import AddClip, TimelineState, apply_cut_batch
from reelio_core.errors import EditConflict, InvalidEdit
from reelio_core.models import Project
from reelio_core.schema import SchemaV1, Timestamp
from reelio_gateway.generation import catalog, prior_scene, resolve, review
from reelio_gateway.generation_models import (
    Generate,
    GenerationApproval,
    GenerationRequest,
    Quote,
    SceneResult,
)
from reelio_gateway.service import digest
from reelio_render.ffmpeg import build_plan
from reelio_workflow.models import RetryPolicy, Run, Summary, Task, TaskId, Workflow

from .security import editor_request
from .workflows import Jobs

router = APIRouter(tags=["video generation"])
ROOT = "/api/projects/{project_id}/generation"


@router.get("/api/generation/models")
def video_models(request: Request):
    return catalog(request.app.state.gateway)


@router.get(ROOT)
def generations(
    project_id: UUID, jobs: Jobs, offset: int = Query(0, ge=0, le=1000000)
) -> list[Summary]:
    return jobs.journal.recent(project_id, offset, generation=True)


@router.post(ROOT, status_code=202)
def generate(
    project_id: UUID, body: GenerationRequest, jobs: Jobs, request: Request
) -> Run:
    if body.previous:
        previous = jobs.journal.get(project_id, body.previous)
        if len(previous.workflow.tasks) != len(body.scenes) or any(
            not isinstance(t.action, Generate) for t in previous.workflow.tasks
        ):
            raise InvalidEdit(
                "Select a previous storyboard with the same number of scenes."
            )
    tasks = []
    for index, shot in enumerate(body.scenes):
        action = Generate(
            shot=shot,
            continuity=body.continuity,
            reuse_from=body.previous if index not in body.regenerate else None,
            regenerated_from=body.previous if index in body.regenerate else None,
        )
        task = Task(
            id=f"scene{index + 1}",
            action=action,
            retry=RetryPolicy(max_attempts=1 if action.remote else 2),
        )
        tasks.append(task)
    workflow = Workflow(
        name=body.name,
        request_id=body.request_id,
        revision=body.revision,
        tasks=tasks,
        parallelism=1,
    )
    if not jobs.journal.lookup(project_id, body.request_id):
        for task in tasks:
            if task.action.reuse_from:
                prior_scene(jobs.store, jobs.journal, project_id, task)
            else:
                resolve(
                    request.app.state.gateway,
                    project_id,
                    task.action,
                    body.request_id,
                    task.id,
                    0,
                )
    return jobs.start(project_id, workflow)


@router.get(ROOT + "/{run_id}/{task_id}/quote")
def quote(
    project_id: UUID, run_id: UUID, task_id: TaskId, request: Request, jobs: Jobs
) -> Quote:
    return review(
        request.app.state.gateway, jobs.journal.get(project_id, run_id), task_id
    )


@router.post(ROOT + "/{run_id}/{task_id}/approve")
def approve_scene(
    project_id: UUID,
    run_id: UUID,
    task_id: TaskId,
    body: GenerationApproval,
    request: Request,
    jobs: Jobs,
) -> Run:
    if not editor_request(request):
        raise HTTPException(403, "Approve charges and uploads in the local editor.")
    current = quote(project_id, run_id, task_id, request, jobs)
    if (
        not body.allow_external
        or not body.allow_cost
        or (current.uploads and not body.allow_media)
        or body.digest != current.digest
    ):
        raise InvalidEdit(
            "Review this scene's current destination, uploads and potential charges."
        )
    return jobs.control(
        project_id, run_id, "approve", task_id, model_grant=current.digest
    )


class Assembly(SchemaV1):
    revision: Timestamp
    replace_run: UUID | None = None


def results(run):
    values = [run.tasks[t.id].artifact for t in run.workflow.tasks]
    if run.status != "succeeded" or not all(
        isinstance(item, SceneResult) for item in values
    ):
        raise InvalidEdit("Only complete generation storyboards can be assembled.")
    return values


@router.post(ROOT + "/{run_id}/assemble")
def assemble(
    project_id: UUID, run_id: UUID, body: Assembly, jobs: Jobs
) -> TimelineState:
    store = jobs.store
    run = jobs.journal.get(project_id, run_id)
    items = results(run)
    token = uuid5(run.id, "assemble")
    if store.planned_edit_revision(project_id, token) is not None:
        return store.timeline_state(project_id)
    snapshot = store.export_snapshot(project_id, body.revision)
    for item in items:
        if digest(store.media_path(project_id, item.asset_id)) != item.sha256:
            raise EditConflict("A generated scene changed.")
    if body.replace_run:
        previous = results(jobs.journal.get(project_id, body.replace_run))
        if (
            len(previous) != len(items)
            or store.planned_edit_revision(
                project_id, uuid5(body.replace_run, "assemble")
            )
            is None
        ):
            raise InvalidEdit(
                "Choose an assembled board with the same number of scenes."
            )
        swaps = {
            a.asset_id: b
            for a, b in zip(previous, items, strict=True)
            if a.asset_id != b.asset_id
        }
        tracks = []
        seen = set()
        for track in snapshot.timeline.tracks:
            clips = []
            for clip in track.clips:
                if clip.asset_id in swaps:
                    replacement = swaps[clip.asset_id]
                    if (
                        clip.asset_id in seen
                        or clip.source_end_us > replacement.duration_us
                    ):
                        raise EditConflict(
                            "Split or shorter replacements need a new edit. Append the board instead."
                        )
                    seen.add(clip.asset_id)
                    clip = clip.model_copy(update={"asset_id": replacement.asset_id})
                clips.append(clip)
            tracks.append(track.model_copy(update={"clips": tuple(clips)}))
        if not swaps or seen != set(swaps):
            raise EditConflict("The original takes are missing or unchanged.")
        timeline = snapshot.timeline.model_copy(update={"tracks": tuple(tracks)})
    else:
        timeline = apply_cut_batch(
            snapshot,
            tuple(
                AddClip(
                    asset_id=item.asset_id,
                    clip_id=uuid5(run_id, t.id + "/clip"),
                    source_end_us=item.duration_us,
                )
                for t, item in zip(run.workflow.tasks, items, strict=True)
            ),
        )
    try:
        build_plan(Project.model_validate({**dict(snapshot), "timeline": timeline}))
    except ValidationError as exc:
        raise InvalidEdit(
            "This storyboard is incompatible with the current timeline."
        ) from exc
    store.apply_planned_edit(project_id, body.revision, token, lambda _: timeline)
    return store.timeline_state(project_id)

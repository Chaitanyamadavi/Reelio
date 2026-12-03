from functools import partial
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, Field

from reelio_core.cut import TimelineState
from reelio_core.errors import InvalidEdit
from reelio_core.models import Duration, Timestamp
from reelio_core.motion import (
    PRESETS,
    MotionReceipt,
    PresetInfo,
    PresetName,
    add_motion,
    add_transition,
    delete_motion,
    delete_transition,
    edit_motion,
    make_preset,
)
from reelio_core.motion_models import (
    Keyframe,
    MotionElement,
    MotionPatch,
    MotionProperties,
    MotionText,
    Transform,
    Transition,
    TransitionInput,
)
from reelio_render.jobs import ExportStatus

from .editing import ExportRequest, Jobs, RevisionRequest
from .projects import Store

router = APIRouter(prefix="/api/projects/{project_id}/motion", tags=["motion"])
catalog = APIRouter(prefix="/api/motion", tags=["motion"])


class MotionRequest(RevisionRequest):
    element: MotionElement


class MotionUpdate(RevisionRequest):
    changes: MotionPatch


class KeyframeRequest(RevisionRequest):
    keyframes: Annotated[tuple[Keyframe, ...], Field(max_length=96)]


class PresetRequest(RevisionRequest):
    preset: PresetName
    start_us: Timestamp
    end_us: Duration
    text: MotionText | None = None
    properties: MotionProperties | None = None
    transform: Transform | None = None
    layer: Annotated[int, Field(strict=True, ge=-100, le=100)] = 0
    animation_duration_us: Duration | None = None


class TransitionRequest(RevisionRequest):
    transition: TransitionInput


class MotionView(BaseModel):
    revision: int
    elements: tuple[MotionElement, ...]
    transitions: tuple[Transition, ...]
    windows: dict[UUID, tuple[int, int, int]]


def _receipt(state: TimelineState, element_id: UUID | None = None) -> MotionReceipt:
    return MotionReceipt(
        revision=state.revision,
        element_id=element_id,
        motion_count=len(state.timeline.motion),
        transition_count=len(state.timeline.transitions),
    )


@catalog.get("/presets")
def list_presets() -> list[PresetInfo]:
    return [
        PresetInfo(name=name, label=label, kind=kind)
        for name, (label, kind, *_rest) in PRESETS.items()
    ]


@router.get("")
def get_motion(project_id: UUID, store: Store) -> MotionView:
    state = store.timeline_state(project_id)
    return MotionView(
        revision=state.revision,
        elements=state.timeline.motion,
        transitions=state.timeline.transitions,
        windows=state.timeline.transition_windows(),
    )


@router.post("", status_code=201)
def create_motion(project_id: UUID, body: MotionRequest, store: Store) -> MotionReceipt:
    state = store.edit_timeline(
        project_id, body.revision, partial(add_motion, element=body.element)
    )
    return _receipt(state, body.element.id)


@router.post("/presets", status_code=201)
def apply_preset(project_id: UUID, body: PresetRequest, store: Store) -> MotionReceipt:
    element = make_preset(
        body.preset,
        body.start_us,
        body.end_us,
        text=body.text,
        properties=body.properties,
        transform=body.transform,
        animation_duration_us=body.animation_duration_us,
        layer=body.layer,
    )
    state = store.edit_timeline(
        project_id, body.revision, partial(add_motion, element=element)
    )
    return _receipt(state, element.id)


@router.patch("/{element_id}")
def change_motion(
    project_id: UUID, element_id: UUID, body: MotionUpdate, store: Store
) -> MotionReceipt:
    changes = {
        key: value
        for key, value in body.changes
        if key != "schema_version" and value is not None
    }
    if not changes:
        raise InvalidEdit("Provide a motion property to change.")
    state = store.edit_timeline(
        project_id,
        body.revision,
        partial(edit_motion, element_id=element_id, changes=changes),
    )
    return _receipt(state, element_id)


@router.put("/{element_id}/keyframes")
def set_keyframes(
    project_id: UUID, element_id: UUID, body: KeyframeRequest, store: Store
) -> MotionReceipt:
    state = store.edit_timeline(
        project_id,
        body.revision,
        partial(
            edit_motion, element_id=element_id, changes={"keyframes": body.keyframes}
        ),
    )
    return _receipt(state, element_id)


@router.post("/{element_id}/delete")
def remove_motion(
    project_id: UUID, element_id: UUID, body: RevisionRequest, store: Store
) -> MotionReceipt:
    return _receipt(
        store.edit_timeline(
            project_id, body.revision, partial(delete_motion, element_id=element_id)
        )
    )


@router.post("/transitions", status_code=201)
def create_transition(
    project_id: UUID, body: TransitionRequest, store: Store
) -> MotionReceipt:
    transition = Transition(**dict(body.transition))
    state = store.edit_timeline(
        project_id, body.revision, partial(add_transition, transition=transition)
    )
    return _receipt(state, transition.id)


@router.post("/transitions/{transition_id}/delete")
def remove_transition(
    project_id: UUID, transition_id: UUID, body: RevisionRequest, store: Store
) -> MotionReceipt:
    return _receipt(
        store.edit_timeline(
            project_id,
            body.revision,
            partial(delete_transition, transition_id=transition_id),
        )
    )


@router.post("/preview", status_code=202)
def preview_motion(
    project_id: UUID, body: ExportRequest, store: Store, jobs: Jobs
) -> ExportStatus:
    return jobs.start(store, project_id, body.revision, preview=True, mode=body.mode)

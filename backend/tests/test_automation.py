from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from reelio_api.automation import Automation, Job, _plan
from reelio_api.main import app
from reelio_api.projects import get_project_store
from reelio_core.errors import InvalidEdit
from reelio_core.models import MediaAsset, ProjectSettings
from reelio_core.store import ProjectSnapshot, ProjectStore, write_document
from reelio_director.agent import AgentError, Direction, Shot, _direction
from reelio_director.models import CreativeBrief
from reelio_director.plans import Cut
from reelio_director.sessions import Session


def proposal(source):
    return Direction(
        title="First Light",
        summary="Open on the action.",
        style="cinematic-intro",
        aspect="16:9",
        pace="balanced",
        accent="#D9A66B",
        intensity=0.5,
        shots=[Shot(source=source, start=0.2, end=1.7)],
    )


def test_agent_plan_keeps_project_scope_and_approval_boundaries(tmp_path):
    source = MediaAsset(filename="footage.mp4", kind="video", duration_us=2_000_000)
    reference = MediaAsset(
        filename="reference.mp4", kind="video", duration_us=3_000_000
    )
    project = (
        ProjectStore(tmp_path)
        .create("Fixture", ProjectSettings())
        .model_copy(update={"assets": (source, reference)})
    )
    before = ProjectSnapshot(project=project, revision=0)
    brief = CreativeBrief(
        objective="Make a cinematic opener",
        sources=(source.id,),
        references=(reference.id,),
    )
    session = Session(project_id=project.id, brief=brief)
    plan = _plan(before, session, brief, proposal(1), "cinematic-intro", [source], [])
    assert plan.target_revision == 0
    assert [(stage.action.kind, stage.approval) for stage in plan.stages] == [
        ("edit", True),
        ("preview", False),
        ("export", True),
    ]
    cuts = [
        item.edit for item in plan.stages[0].action.operations if isinstance(item, Cut)
    ]
    assert len(cuts) == 1 and cuts[0].asset_id == source.id
    assert cuts[0].source_end_us == 1_700_000
    from reelio_director.agent import CanvasDirection
    from reelio_director.plans import Camera

    intent = CanvasDirection(mode="fit", scale=1, x=0, y=0, background="blur", edge=720)
    square = proposal(1).model_copy(update={"aspect": "1:1", "canvas": intent})
    plan = _plan(before, session, brief, square, "cinematic-intro", [source], [])
    change = next(
        item.edit.change
        for item in plan.stages[0].action.operations
        if isinstance(item, Camera)
    )
    assert change.canvas.aspect == "1:1" and change.canvas.framing.mode == "fit"
    assert change.background.mode == "blur"
    square.canvas = intent.model_copy(
        update={"mode": "manual", "x": 0.2, "clip_number": 1, "background": "keep"}
    )
    scoped = _plan(before, session, brief, square, "cinematic-intro", [source], [])
    adjust = next(
        item.edit.change
        for item in scoped.stages[0].action.operations
        if isinstance(item, Camera)
    )
    assert adjust.clip_id == cuts[0].clip_id and adjust.framing.x == 0.2
    square.canvas = intent.model_copy(
        update={"sizing": "custom", "width": 950, "height": 510}
    )
    custom = _plan(before, session, brief, square, "cinematic-intro", [source], [])
    adjust = next(
        item.edit.change
        for item in custom.stages[0].action.operations
        if isinstance(item, Camera)
    )
    assert adjust.canvas.width == 950 and adjust.canvas.height == 510
    with pytest.raises(InvalidEdit, match="outside this edit"):
        _plan(before, session, brief, proposal(2), "cinematic-intro", [source], [])


def test_rate_limit_is_reported_without_exposing_vendor_output():
    with pytest.raises(AgentError, match="usage limit") as error:
        _direction("codex", "", "429 rate_limit test-private-context", 1)
    assert "test-private-context" not in str(error.value)


def test_agent_trigger_and_cancellation_require_editor_origin(tmp_path, monkeypatch):
    project, job = uuid4(), uuid4()
    monkeypatch.setitem(
        app.dependency_overrides, get_project_store, lambda: ProjectStore(tmp_path)
    )
    path = f"/api/projects/{project}/automation"
    body = {"provider": "codex", "instruction": "Cut an opener", "authorized": True}
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.post(path, json=body).status_code == 422
        assert client.post(f"{path}/{job}/cancel").status_code == 422
        assert (
            client.post(
                path, json=body, headers={"origin": "https://external.invalid"}
            ).status_code
            == 403
        )


def test_latest_agent_session_survives_relaunch_and_interrupted_request(tmp_path):
    store = ProjectStore(tmp_path)
    project = store.create("Fixture", ProjectSettings())
    session, job = uuid4(), uuid4()
    path = store.director_directory(project.id) / "latest-agent-edit.json"
    path.parent.mkdir()
    write_document(Job(id=job, project=project.id, session=session), path)
    result = Automation().latest(store, project.id)
    assert result.session == session and result.status == "cancelled"
    assert "interrupted" in result.stage


def test_agent_review_tracks_applied_cuts_and_protects_manual_trims(tmp_path):
    from reelio_api.automation import _current_shots, _review
    from reelio_core.cut import TrimClip, apply_cut
    from reelio_director.sessions import Receipt, Version

    source = MediaAsset(filename="private.mp4", kind="video", duration_us=2_000_000)
    project = (
        ProjectStore(tmp_path)
        .create("Review", ProjectSettings())
        .model_copy(update={"assets": (source,)})
    )
    brief = CreativeBrief(objective="Make an opener", sources=(source.id,))
    session = Session(project_id=project.id, brief=brief)
    before = ProjectSnapshot(project=project, revision=0)
    plan = _plan(before, session, brief, proposal(1), "cinematic-intro", [source], [])
    review = _review(plan)
    assert review.plan_id == plan.id
    assert review.title == "First Light" and review.aspect == "16:9"
    assert review.cuts[0].source_start_us == 200_000
    assert review.cuts[0].source_end_us == 1_700_000
    assert not review.captions
    assert _current_shots(project, session, [source]) == []
    cut = plan.stages[0].action.operations[0].edit
    applied = project.model_copy(update={"timeline": apply_cut(project, cut)})
    assert _current_shots(applied, session, [source]) is None
    version = Version(
        plan=plan,
        cursor_revision=1,
        receipts=(Receipt(stage_id=plan.stages[0].id, status="succeeded"),),
    )
    saved = session.model_copy(update={"versions": (version,)})
    assert _current_shots(applied, saved, [source]) == [
        {"source": 1, "start": 0.2, "end": 1.7}
    ]
    assert _current_shots(applied, saved, []) is None
    trimmed = applied.model_copy(
        update={
            "timeline": apply_cut(
                applied,
                TrimClip(
                    clip_id=cut.clip_id,
                    source_start_us=400_000,
                    source_end_us=1_600_000,
                ),
            )
        }
    )
    assert _current_shots(trimmed, saved, [source]) is None
    protected = _plan(
        ProjectSnapshot(project=trimmed, revision=2),
        saved,
        brief,
        proposal(1),
        "cinematic-intro",
        [source],
        [],
    )
    assert not any(
        isinstance(item, Cut) for item in protected.stages[0].action.operations
    )
    assert _review(protected).cuts == ()


def test_agent_review_uses_clamped_end_and_validates_actual_length():
    from reelio_api.automation import _shots

    source = MediaAsset(filename="video.mp4", kind="video", duration_us=2_000_000)
    direction = proposal(1)
    direction.shots = [Shot(source=1, start=1.8, end=2.015)]
    assert _shots(direction, [source]) == [(source, 1_800_000, 2_000_000)]
    direction.shots = [Shot(source=1, start=1.91, end=2.015)]
    with pytest.raises(InvalidEdit, match="outside"):
        _shots(direction, [source])

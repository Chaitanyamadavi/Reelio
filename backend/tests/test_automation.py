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

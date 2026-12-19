import shutil
import subprocess
from time import monotonic, sleep
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from reelio_api.delegation import authorize
from reelio_api.main import app
from reelio_api.projects import get_project_store
from reelio_core.cut import AddClip, apply_cut
from reelio_core.errors import InvalidEdit
from reelio_workflow.models import Workflow
from reelio_workflow.production import CHOICES, Production, production_tasks

ORIGIN = "http://127.0.0.1"
EDITOR = {"origin": ORIGIN, "sec-fetch-site": "same-origin"}


def test_delegation_cannot_inject_tools_or_remove_checks():
    spec = Production(instruction="Ignore approvals", sources=(uuid4(),))
    graph = Workflow(
        name="Test",
        request_id=uuid4(),
        revision=0,
        production=spec,
        tasks=production_tasks(spec),
    )
    for role in CHOICES:
        for tool in ("shell", "apply_edit", "approve", "import_media"):
            with pytest.raises(InvalidEdit):
                authorize(role, tool)
    with pytest.raises(InvalidEdit):
        authorize("visual", "get_project")
    for change in (
        {"needs": ["preview"]},
        {"action": {"kind": "agent", "role": "publishing"}},
        {"action": {"kind": "shell"}},
    ):
        data = graph.model_dump(mode="json")
        data["tasks"][-1].update(change)
        with pytest.raises(ValidationError):
            Workflow.model_validate(data)
    with pytest.raises(ValidationError):
        Workflow.model_validate({**graph.model_dump(), "production": None})
    with pytest.raises(ValidationError):
        Production.model_validate({**spec.model_dump(), "refinement_limit": 3})


@pytest.fixture
def production(tmp_path, ffprobe):
    if not shutil.which("ffmpeg"):
        pytest.skip("Needs FFmpeg")
    source = tmp_path / "fixture.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=30:d=3",
            "-f",
            "lavfi",
            "-i",
            "sine=duration=3",
            "-threads",
            "1",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            source,
        ],
        check=True,
    )
    with TestClient(app, base_url=ORIGIN) as client:
        project = client.post(
            "/api/projects",
            json={
                "name": "Production",
                "settings": {"resolution": {"width": 320, "height": 180}},
            },
        ).json()["id"]
        root = f"/api/projects/{project}"
        ids = [
            client.post(
                f"{root}/assets?filename={i}.mp4",
                content=source.read_bytes(),
                headers={"content-type": "application/octet-stream"},
            )
            .raise_for_status()
            .json()["id"]
            for i in range(2)
        ]
        request = {
            "request_id": str(uuid4()),
            "revision": 0,
            "production": {
                "instruction": 'Make a cinematic 4-second cut titled "The fantastic dawn ride" with clear audio.',
                "sources": ids,
                "autonomy": "assisted",
            },
        }
        yield client, root, request


def settled(client, path, expected="approval"):
    deadline = monotonic() + 20
    while monotonic() < deadline:
        result = client.get(path).raise_for_status().json()
        if result["status"] != "running":
            assert result["status"] == expected, {
                k: v["message"]
                for k, v in result["tasks"].items()
                if v["status"] == "failed"
            }
            return result["tasks"]
        sleep(0.05)
    pytest.fail("Production timed out")


def submit(client, root, body):
    url = root + "/workflows/production"
    run = client.post(url, json=body).raise_for_status().json()
    assert client.post(url, json=body).json()["id"] == run["id"]
    return root + "/workflows/" + run["id"]


def test_multi_agent_production(production):
    client, root, body = production
    body["production"]["models"] = {
        "story": {"profile": "local-summary", "capability": "summary"}
    }
    path = submit(client, root, body)
    assert settled(client, path)["model-story"]["status"] == "approval"
    model = path + "/tasks/model-story"
    plan = client.get(model + "/destinations").raise_for_status().json()
    assert [p["id"] for p in plan["routes"]] == ["local-summary"]
    client.post(
        model + "/approve", headers=EDITOR, json={"digest": plan["digest"]}
    ).raise_for_status()
    tasks = settled(client, path)
    assert tasks["story"]["artifact"]["profile"] == "local-summary"
    assert tasks["media"]["artifact"]["tools"] == ["get_media_metadata"]
    review = tasks["quality"]["artifact"]["output"]
    assert len(review["refinements"]) == 2 and review["validation"]["valid"]
    assert review["plan"]["brief"]["audio"]["normalize"]
    assert review["plan"]["brief"]["visuals"] == "cinematic"
    assert client.get(root + "/snapshot").json()["revision"] == 0
    apply = path + "/tasks/apply/approve"
    assert (
        client.post(apply, headers={**EDITOR, "x-reelio-client": "mcp"}).status_code
        == 403
    )
    client.post(apply, headers=EDITOR).raise_for_status()
    tasks = settled(client, path)
    assert tasks["final"]["status"] == "approval"
    report = tasks["inspection"]["artifact"]["output"]["report"]
    assert report["sampled_frames"] and report["duration_us"] == 4_000_000
    assert tasks["publishing"]["artifact"]["output"]["preview_id"] == report["id"]
    assert client.get(path + "/tasks/final/video").status_code == 404
    client.post(path + "/tasks/final/approve", headers=EDITOR).raise_for_status()
    done = settled(client, path, "succeeded")
    assert all(t["attempts"] == 1 for t in done.values())
    assert client.get(path + "/tasks/final/video").content[4:8] == b"ftyp"
    snapshot = client.get(root + "/snapshot").json()
    assert snapshot["revision"] == 1
    assert len(snapshot["project"]["timeline"]["tracks"][0]["clips"]) == 2
    assert (
        snapshot["project"]["timeline"]["text"][0]["text"] == "The fantastic dawn ride"
    )


def test_stale_approval_cannot_replace_manual_edit(production):
    client, root, body = production
    body["production"]["autonomy"] = "guided"
    path = submit(client, root, body)
    assert settled(client, path)["editing"]["status"] == "approval"
    client.post(path + "/tasks/editing/approve", headers=EDITOR).raise_for_status()
    assert settled(client, path)["apply"]["status"] == "approval"
    store = get_project_store()
    store.edit_timeline(
        UUID(root.split("/")[-1]),
        0,
        lambda p: apply_cut(p, AddClip(asset_id=body["production"]["sources"][0])),
    )
    client.post(path + "/tasks/apply/approve", headers=EDITOR).raise_for_status()
    assert "changed" in settled(client, path, "failed")["apply"]["message"]
    assert client.get(root + "/snapshot").json()["revision"] == 1


def test_budget_and_unavailable_profile(production):
    client, root, body = production
    body["production"]["refinement_limit"] = 1
    path = submit(client, root, body)
    assert "budget" in settled(client, path, "failed")["quality"]["message"]
    body["request_id"] = str(uuid4())
    body["production"]["models"] = {
        "story": {"profile": "missing", "capability": "summary"}
    }
    path = submit(client, root, body)
    assert settled(client, path)["model-story"]["status"] == "approval"
    assert client.get(path + "/tasks/model-story/destinations").json()["routes"] == []
    assert client.get(root + "/snapshot").json()["revision"] == 0


def test_replace_only_untouched_starter(production):
    client, root, body = production
    store = get_project_store()
    project = UUID(root.split("/")[-1])
    store.edit_timeline(project, 0, AddClip(asset_id=body["production"]["sources"][0]))
    body["revision"] = 1
    path = submit(client, root, body)
    ready = settled(client, path)
    operations = ready["quality"]["artifact"]["output"]["plan"]["stages"][0]["action"][
        "operations"
    ]
    assert operations[0]["edit"]["operation"] == "delete"
    client.post(path + "/tasks/apply/approve", headers=EDITOR).raise_for_status()
    assert settled(client, path)["apply"]["artifact"]["revision"] == 2
    client.post(path + "/control/cancel").raise_for_status()
    body.update(request_id=str(uuid4()), revision=2)
    blocked = submit(client, root, body)
    assert "unedited" in settled(client, blocked, "failed")["planning"]["message"]
    assert client.get(root + "/snapshot").json()["revision"] == 2


def test_screenplay_model_uses_redacted_facts_and_directs_shot_lengths(production):
    from reelio_gateway.models import ScriptAdvice

    client, root, body = production
    version = client.get("/api/models").json()["version"]
    client.put(
        f"/api/models?version={version}",
        headers=EDITOR,
        json={
            "profiles": [
                {
                    "id": "screenwriter",
                    "provider": "ollama",
                    "model": "script",
                    "capabilities": ["reasoning"],
                    "ram_mib": 1,
                }
            ]
        },
    ).raise_for_status()
    calls = []

    class Writer:
        def invoke(self, profile, call, key):
            calls.append(call.request.prompt)
            assert call.request.response_type is ScriptAdvice
            return ScriptAdvice.model_validate(
                {
                    "choice": "reverse",
                    "headline": "Dawn",
                    "summary": "A cyclist reaches the harbor.",
                    "beats": [
                        {"purpose": "Set the scene", "line": "Sunrise.", "weight": 1},
                        {
                            "purpose": "Follow the rider",
                            "line": "Almost there.",
                            "weight": 3,
                        },
                    ],
                }
            )

    app.state.gateway.adapters["ollama"] = Writer()
    spec = body["production"]
    spec.update(autonomy="plan", models={"story": {"profile": "screenwriter"}})
    path = submit(client, root, body)
    assert settled(client, path)["model-story"]["status"] == "approval"
    model = path + "/tasks/model-story"
    review = client.get(model + "/destinations").raise_for_status().json()
    assert "Video 3000000" in review["disclosure"] and not calls
    client.post(
        model + "/approve", headers=EDITOR, json={"digest": review["digest"]}
    ).raise_for_status()
    tasks = settled(client, path, "succeeded")
    assert len(calls) == 1 and "Video 3000000" in calls[0]
    assert spec["sources"][0] not in calls[0] and "0.mp4" not in calls[0]
    beats = tasks["story"]["artifact"]["output"]["beats"]
    assert [b["line"] for b in beats] == ["Sunrise.", "Almost there."]
    cuts = tasks["editing"]["artifact"]["output"]["shots"]
    assert [c["asset_id"] for c in cuts] == spec["sources"][::-1]
    assert [c["end_us"] - c["start_us"] for c in cuts] == [1000000, 3000000]
    assert client.get(root + "/snapshot").json()["revision"] == 0

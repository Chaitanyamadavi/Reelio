import base64
import json
import os
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import ValidationError

from reelio_api.main import app
from reelio_director import agent
from reelio_gateway.models import Brief, Inference, Profile, Settings
from reelio_gateway.providers import Call, Ollama, Unavailable
from reelio_gateway.registry import Registry
from reelio_workflow.scheduler import Capacity

MASTER = Fernet.generate_key().decode()
ORIGIN = "http://127.0.0.1"
EDITOR = {"origin": ORIGIN, "sec-fetch-site": "same-origin"}
MCP = {**EDITOR, "x-reelio-client": "mcp"}
PROMPT = "The sun rises over a bay. A ship sails across the bay. The crew waves."


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("REELIO_GATEWAY_KEY", MASTER)
    monkeypatch.setenv("REELIO_MODEL_API_ORIGINS", "https://model.example")
    with TestClient(app, base_url=ORIGIN) as client:
        project = (
            client.post("/api/projects", json={"name": "Gateway"})
            .raise_for_status()
            .json()["id"]
        )
        yield client, f"/api/projects/{project}"


def configure(client, profiles, **options):
    version = client.get("/api/models").json()["version"]
    return (
        client.put(
            f"/api/models?version={version}",
            headers=EDITOR,
            json={"profiles": profiles, **options},
        )
        .raise_for_status()
        .json()
    )


def wait(client, path, status="approval"):
    until = monotonic() + 8
    while monotonic() < until:
        run = client.get(path).raise_for_status().json()
        if run["status"] == status:
            return run["tasks"]["step"]
        sleep(0.025)
    pytest.fail(str(run))


def submit(api, cap="summary", **params):
    client, project = api
    body = {
        "name": "Brief",
        "request_id": str(uuid4()),
        "revision": 0,
        "tasks": [
            {
                "id": "step",
                "action": {
                    "kind": "model",
                    "capability": cap,
                    "prompt": PROMPT,
                    **params,
                },
            }
        ],
    }
    base = project + "/workflows"
    path = base + "/" + client.post(base, json=body).raise_for_status().json()["id"]
    wait(client, path)
    review = client.get(path + "/tasks/step/destinations").raise_for_status().json()
    return path, review


def approve(client, path, review, external=False):
    return client.post(
        path + "/tasks/step/approve",
        headers=EDITOR,
        json={"digest": review["digest"], "allow_external": external},
    )


def test_local_then_remote_same_task_with_fallback_and_explicit_consent(
    api, monkeypatch
):
    client, _ = api
    first, plan = submit(api)
    assert not plan["external"]
    approve(client, first, plan).raise_for_status()
    local = wait(client, first, "succeeded")
    assert local["artifact"]["provider"] == "numpy"
    second, again = submit(api)
    assert approve(client, second, plan).status_code == 422
    approve(client, second, again).raise_for_status()
    assert wait(client, second, "succeeded")["cached"]
    assert client.get("/api/models/usage").json()[0]["cost_usd"] == 0

    calls = []

    def respond(provider, context, cancel, model, instruction, *, usage):
        calls.append((provider, context, model))
        usage.update(input_tokens=100, output_tokens=20)
        return Brief(title="Harbor", summary="A ship departs.")

    monkeypatch.setattr(agent, "structured", respond)
    profiles = client.get("/api/models").json()["settings"]["profiles"]
    profiles[0]["gpu_mib"] = 500
    profiles[3].update(enabled=True, input_per_million=2, output_per_million=5)
    app.state.gateway.capacity = lambda gpu: Capacity(8, 4096, 0)
    configure(client, profiles, fallback=True)
    third, remote = submit(api)
    assert remote["external"] and len(remote["routes"]) == 2
    assert approve(client, third, remote).status_code == 422
    assert (
        client.post(
            third + "/tasks/step/approve",
            headers=MCP,
            json={"digest": remote["digest"], "allow_external": True},
        ).status_code
        == 403
    )
    assert not calls
    approve(client, third, remote, True).raise_for_status()
    result = wait(client, third, "succeeded")
    assert result["artifact"]["usage"]["cost_usd"] == pytest.approx(0.0003)
    assert calls == [("codex", PROMPT, Brief)]
    assert [x["status"] for x in client.get("/api/models/usage").json()[:2]] == [
        "success",
        "capacity",
    ]
    configure(client, profiles, fallback=False)
    fourth, only_local = submit(api)
    assert not only_local["external"]
    approve(client, fourth, only_local).raise_for_status()
    wait(client, fourth, "failed")
    assert len(calls) == 1


def test_remote_media_is_bound_to_review_and_key_never_returned(
    api, ffprobe, png_bytes, monkeypatch
):
    client, root = api
    asset = (
        client.post(
            root + "/assets?filename=coast.png",
            headers={"content-type": "application/octet-stream"},
            content=png_bytes,
        )
        .raise_for_status()
        .json()
    )
    profile = {
        "id": "cloud",
        "provider": "ollama_api",
        "model": "vision",
        "origin": "https://model.example",
        "capabilities": ["vision"],
    }
    assert (
        client.put(
            "/api/models?version=0", headers=MCP, json={"profiles": [profile]}
        ).status_code
        == 403
    )
    data = configure(client, [profile])
    path, review = submit(api, "vision", asset_id=asset["id"])
    assert "JPEG" in review["disclosure"]
    secret = "only-a-test-credential"
    url = f"/api/models/cloud/credential?version={data['version']}"
    assert client.put(url, headers=MCP, content=secret).status_code == 403
    response = client.put(url, headers=EDITOR, content=secret).raise_for_status()
    assert secret not in response.text and response.json()["credentials"] == ["cloud"]
    gateway = app.state.gateway
    assert secret.encode() not in gateway.registry.path.read_bytes()
    assert Registry(gateway.store.root, MASTER).key(Profile(**profile)) == secret
    seen = []

    def send(req):
        seen.append(req)
        return httpx.Response(
            200, json={"message": {"content": "Image received."}, "done": True}
        )

    gateway.adapters["ollama_api"] = Ollama(httpx.MockTransport(send))
    assert approve(client, path, review, True).status_code == 422
    fresh = client.get(path + "/tasks/step/destinations").json()
    assert approve(client, path, fresh).status_code == 422
    assert not seen
    approve(client, path, fresh, True).raise_for_status()
    wait(client, path, "succeeded")
    assert len(seen) == 1
    assert seen[0].headers["authorization"] == "Bearer " + secret
    assert b"coast.png" not in seen[0].content
    assert (
        base64.b64decode(json.loads(seen[0].content)["messages"][0]["images"][0])[:2]
        == b"\xff\xd8"
    )
    assert secret not in client.get("/api/models/usage").text + client.get(path).text
    assert not configure(client, [{**profile, "model": "other"}])["credentials"]
    assert "REELIO_GATEWAY_KEY" not in os.environ
    assert Registry(gateway.store.root).cipher is None


@pytest.mark.parametrize(
    "response", ["not json", '{"title":"x"}', '{"title":"t","summary":"s","other":5}']
)
def test_ollama_contract_rejects_bad_answers(response):
    def handler(request):
        body = json.loads(request.content)
        if request.url.path == "/api/show":
            return httpx.Response(
                200,
                json={"capabilities": ["completion"], "model_info": {"arch": "local"}},
            )
        assert body["format"]["additionalProperties"] is False
        assert body["stream"] is False
        return httpx.Response(
            200, json={"message": {"content": response}, "done": True}
        )

    p = Profile(
        id="machine", provider="ollama", model="local", capabilities=["reasoning"]
    )
    call = Call(Inference(capability="reasoning", prompt=PROMPT), None, Event())
    with pytest.raises(ValidationError):
        Ollama(httpx.MockTransport(handler)).invoke(p, call, None)


def test_local_ollama_embeddings_and_cloud_alias_denial():
    requests = []

    def handler(request):
        requests.append(request.url.path)
        if request.url.path == "/api/show":
            return httpx.Response(
                200,
                json={
                    "model_info": {"arch": "real"},
                    "capabilities": ["embedding"],
                    "remote_host": "https://ollama.com" if len(requests) > 2 else "",
                },
            )
        assert json.loads(request.content)["input"] == PROMPT
        return httpx.Response(
            200, json={"embeddings": [[0.5, 0.3]], "prompt_eval_count": 7}
        )

    p = Profile(
        id="embed", provider="ollama", model="encoder", capabilities=["embedding"]
    )
    call = Call(Inference(capability="embedding", prompt=PROMPT), None, Event())
    adapter = Ollama(httpx.MockTransport(handler))
    assert adapter.invoke(p, call, None) == (0.5, 0.3)
    assert call.usage.input_tokens == 7
    with pytest.raises(Unavailable):
        adapter.invoke(p, call, None)
    assert requests == ["/api/show", "/api/embed", "/api/show"]


@pytest.mark.parametrize(
    "bad",
    [
        dict(provider="ollama", model="x:cloud", capabilities=["text"]),
        dict(
            provider="ollama_api",
            origin="http://localhost:8000",
            model="x",
            capabilities=["text"],
        ),
        dict(
            provider="ollama_api",
            origin="https://ollama.com",
            model="x",
            capabilities=["reasoning"],
        ),
        dict(provider="claude", model="default", capabilities=["vision"]),
        dict(provider="comfyui", model="../file", capabilities=["image_generation"]),
    ],
)
def test_unsupported_configuration(bad):
    with pytest.raises(ValidationError):
        Settings(profiles=[{"id": "bad", **bad}])


@pytest.mark.parametrize(
    "cap,node", [("image_generation", "SaveImage"), ("video_generation", "SaveVideo")]
)
def test_comfy_graph_submission_history_and_retrieval(
    api, cap, node, tmp_path, monkeypatch, png_bytes
):
    from reelio_gateway.providers import Comfy

    client, _ = api
    monkeypatch.setenv("REELIO_COMFY_DIR", str(tmp_path))
    graph = {
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": "REELIO_PROMPT"}},
        "9": {"class_type": node, "inputs": {}},
    }
    (tmp_path / "fixture.json").write_text(json.dumps(graph))
    configure(
        client,
        [dict(id="art", provider="comfyui", model="fixture", capabilities=[cap])],
    )
    job = str(uuid4())
    payload = png_bytes if node == "SaveImage" else b"\x00\x00\x00\x18ftypisom"
    file = {"type": "output", "filename": "file", "subfolder": ""}

    def serve(req):
        if req.url.path == "/prompt":
            assert json.loads(req.content)["prompt"]["7"]["inputs"]["text"] == PROMPT
            return httpx.Response(200, json={"prompt_id": job})
        if req.url.path == "/history/" + job:
            return httpx.Response(
                200,
                json={
                    job: {
                        "status": {"status_str": "success"},
                        "outputs": {"9": {"images": [file]}},
                    }
                },
            )
        assert req.url.path == "/view" and dict(req.url.params) == file
        return httpx.Response(200, content=payload)

    app.state.gateway.adapters["comfyui"] = Comfy(httpx.MockTransport(serve))
    path, review = submit(api, cap)
    approve(client, path, review).raise_for_status()
    wait(client, path, "succeeded")
    assert client.get(path + "/tasks/step/generated").content == payload
    assert (
        client.get(
            path.replace(path.split("/")[3], str(uuid4())) + "/tasks/step/generated"
        ).status_code
        == 404
    )


def test_pinned_editor_agent_ignores_fallback_configuration(api, monkeypatch):
    client, _ = api
    calls = []

    def respond(provider, context, cancel, model, instruction, *, usage):
        calls.append(provider)
        usage.update(input_tokens=50, output_tokens=2, cost_usd=0.01)
        return agent.CaptionDirection(
            colour="#FAFAFA",
            bold=None,
            emphasis=None,
            emphasis_colour=None,
            animation=None,
            punch_seconds=None,
        )

    monkeypatch.setattr(agent, "structured", respond)
    res = client.post(
        "/api/director/suggest",
        headers={**EDITOR, "X-Reelio-Director-Consent": "user-approved"},
        json={"provider": "claude", "task": "short", "context": "Style a title"},
    )
    assert res.raise_for_status().json()["colour"] == "#FAFAFA"
    assert calls == ["claude"]
    assert client.get("/api/models/usage").json()[0]["cost_usd"] == 0.01


def test_video_dependency_sends_only_three_sampled_frames(api, ffprobe, tmp_path):
    import shutil
    import subprocess

    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg required")
    path = tmp_path / "fixture.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=128x90:rate=20:duration=1",
            "-f",
            "lavfi",
            "-i",
            "sine=duration=1",
            "-threads",
            "1",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
    )
    client, root = api
    source = (
        client.post(
            root + "/assets?filename=private.mp4",
            content=path.read_bytes(),
            headers={"content-type": "application/octet-stream"},
        )
        .raise_for_status()
        .json()
    )
    configure(
        client,
        [dict(id="local", provider="ollama", model="vision", capabilities=["video"])],
    )
    calls = []

    def handle(request):
        if request.url.path == "/api/show":
            return httpx.Response(
                200, json={"model_info": {"arch": "local"}, "capabilities": ["vision"]}
            )
        calls.append(json.loads(request.content))
        return httpx.Response(
            200, json={"done": True, "message": {"content": "Color bars"}}
        )

    app.state.gateway.adapters["ollama"] = Ollama(httpx.MockTransport(handle))
    body = {
        "name": "Frames",
        "request_id": str(uuid4()),
        "revision": 0,
        "tasks": [
            {"id": "source", "action": {"kind": "import", "asset_id": source["id"]}},
            {
                "id": "step",
                "needs": ["source"],
                "action": {
                    "kind": "model",
                    "capability": "video",
                    "prompt": "Describe the test.",
                },
            },
        ],
    }
    base = root + "/workflows"
    run = base + "/" + client.post(base, json=body).raise_for_status().json()["id"]
    wait(client, run)
    review = client.get(run + "/tasks/step/destinations").json()
    assert not review["external"] and not calls
    approve(client, run, review).raise_for_status()
    wait(client, run, "succeeded")
    message = calls[0]["messages"][0]
    assert len(set(message["images"])) == 3
    assert all(base64.b64decode(s).startswith(b"\xff\xd8") for s in message["images"])
    assert "private.mp4" not in str(calls)
    assert set(message) == {"role", "content", "images"}

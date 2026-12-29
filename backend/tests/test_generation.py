"""Production acceptance tests. No generation server or network credential required."""

import json
import subprocess
from time import monotonic, sleep
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from reelio_api.main import app

EDITOR = {"origin": "http://127.0.0.1", "sec-fetch-site": "same-origin"}


@pytest.fixture
def studio(tmp_path, ffprobe, monkeypatch):
    monkeypatch.setenv("REELIO_GATEWAY_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("REELIO_MODEL_API_ORIGINS", "https://generator.invalid")
    monkeypatch.setenv("REELIO_COMFY_DIR", str(tmp_path))
    with TestClient(app, base_url=EDITOR["origin"]) as client:
        project = (
            client.post(
                "/api/projects",
                json={
                    "name": "Demo",
                    "settings": {
                        "resolution": {"width": 480, "height": 270},
                        "frame_rate": {"numerator": 24, "denominator": 1},
                    },
                },
            )
            .raise_for_status()
            .json()
        )
        root = "/api/projects/" + project["id"]

        def upload(file):
            return (
                client.post(
                    root + "/assets",
                    params={"filename": file.name},
                    headers={"Content-Type": "application/octet-stream"},
                    content=file.read_bytes(),
                )
                .raise_for_status()
                .json()["id"]
            )

        image, video = tmp_path / "photo.png", tmp_path / "footage.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x180:rate=24:duration=2",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=2",
                "-threads",
                "1",
                "-c:v",
                "libx264",
                "-c:a",
                "aac",
                video,
            ],
            check=True,
        )
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-i",
                video,
                "-frames:v",
                "1",
                "-threads",
                "1",
                image,
            ],
            check=True,
        )
        yield client, root, upload(image), upload(video)


def wait(client, path, expected="succeeded", timeout=90):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        state = client.get(path).raise_for_status().json()
        if state["status"] == expected:
            return state
        assert state["status"] != "failed", state.get("tasks", state)
        sleep(0.1)
    pytest.fail(f"Timeout waiting for {path} {state}")


def test_all_modes_reuse_assemble_and_export(studio, tmp_path):
    client, root, image, video = studio
    shots = [
        dict(workflow=kind, seconds=1, prompt="Explore the coast", source_id=source)
        for kind, source in [
            ("text", None),
            ("image", image),
            ("stylize", video),
            ("screenshot", image),
            ("product", image),
            ("promo", video),
            ("intro", None),
            ("outro", None),
            ("background", None),
            ("replace", video),
        ]
    ]
    shots[-1]["background_id"] = image
    shots.append(
        dict(
            workflow="text",
            engine="manual",
            seconds=1,
            prompt="Final take",
            take_id=video,
        )
    )
    body = dict(
        request_id=str(uuid4()),
        revision=0,
        continuity={"reference_id": image, "direction": "blue coast"},
        scenes=shots,
    )
    path = root + "/generation"
    run = client.post(path, json=body).raise_for_status().json()["id"]
    assert client.post(path, json=body).json()["id"] == run
    done = wait(client, root + "/workflows/" + run)
    assert client.get(path).json()[0]["id"] == run
    assets = [t["artifact"]["asset_id"] for t in done["tasks"].values()]
    assert len(set(assets)) == len(shots)
    assert all(
        t["artifact"]["duration_us"] == 1_000_000 for t in done["tasks"].values()
    )
    timeline = (
        client.post(path + "/" + run + "/assemble", json={"revision": 0})
        .raise_for_status()
        .json()
    )
    assert timeline["revision"] == 1 and timeline["can_undo"]
    assert [x["asset_id"] for x in timeline["timeline"]["tracks"][0]["clips"]] == assets
    assert (
        client.post(path + "/" + run + "/assemble", json={"revision": 0}).json()[
            "revision"
        ]
        == 1
    )
    shots[0]["prompt"] = "Another opening"
    body.update(previous=run, regenerate=[1], request_id=str(uuid4()), revision=1)
    assert client.post(path, json=body).is_error
    body["regenerate"] = [0]
    revised = client.post(path, json=body).raise_for_status().json()["id"]
    next_run = wait(client, root + "/workflows/" + revised)
    assert next_run["tasks"]["scene1"]["artifact"]["asset_id"] != assets[0]
    assert all(t["cached"] for t in list(next_run["tasks"].values())[1:])
    target = path + "/" + revised + "/assemble"
    assert client.post(target, json={"revision": 0}).status_code == 409
    updated = (
        client.post(target, json={"revision": 1, "replace_run": run})
        .raise_for_status()
        .json()
    )
    assert [x["asset_id"] for x in updated["timeline"]["tracks"][0]["clips"]][
        1:
    ] == assets[1:]
    job = (
        client.post(root + "/exports", json={"revision": 2, "mode": "eco"})
        .raise_for_status()
        .json()
    )
    export = root + "/exports/" + job["id"]
    wait(client, export)
    out = tmp_path / "result.mp4"
    out.write_bytes(client.get(export + "/video").raise_for_status().content)
    info = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", out]
        )
    )
    streams = {s["codec_type"]: s for s in info["streams"]}
    assert streams["video"]["nb_frames"] == "264"
    assert abs(float(streams["audio"]["duration"]) - 11) < 0.08
    subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", out, "-f", "null", "-"], check=True
    )
    before = (
        client.post(root + "/timeline/undo", json={"revision": 2})
        .raise_for_status()
        .json()
    )
    assert before["timeline"] == timeline["timeline"]


def test_remote_preflight_credentials_and_explicit_grants(studio, tmp_path):
    client, root, image, _ = studio
    graph = {
        "1": {"class_type": "CLIPTextEncode", "inputs": {"text": "REELIO_PROMPT"}},
        "2": {"class_type": "SaveVideo", "inputs": {}},
        "3": {"class_type": "LoadImage", "inputs": {"image": "REELIO_SOURCE"}},
    }
    (tmp_path / "coast.json").write_text(json.dumps(graph))
    config = {
        "profiles": [
            {
                "id": "remote",
                "model": "coast",
                "provider": "comfy_api",
                "origin": "https://generator.invalid",
                "usd_per_scene": 1.25,
                "capabilities": ["video_generation"],
            }
        ]
    }
    client.put("/api/models?version=0", headers=EDITOR, json=config).raise_for_status()
    credential = client.put(
        "/api/models/remote/credential?version=1",
        headers=EDITOR,
        content="unusable-local-test-key",
    ).raise_for_status()
    assert "unusable-local-test-key" not in credential.text
    spec = dict(
        workflow="image",
        engine="comfy_api",
        source_id=image,
        profile="remote",
        prompt="Coast",
    )
    body = dict(request_id=str(uuid4()), revision=0, scenes=[spec])
    run = client.post(root + "/generation", json=body).raise_for_status().json()["id"]
    path = root + "/workflows/" + run
    wait(client, path, "approval")
    assert client.post(path + "/tasks/scene1/approve", headers=EDITOR).is_error
    task = root + "/generation/" + run + "/scene1"
    quote = client.get(task + "/quote").raise_for_status().json()
    assert quote["uploads"] == [image] and quote["estimated_usd"] == 1.25
    assert "Coast" in quote["prompt"] and quote["seed"] == 42
    assert "unusable-local-test-key" not in json.dumps(quote)
    consent = dict(
        digest=quote["digest"], allow_cost=True, allow_media=True, allow_external=True
    )
    for flag in ("allow_cost", "allow_media", "allow_external"):
        assert client.post(
            task + "/approve", headers=EDITOR, json={**consent, flag: False}
        ).is_error
    assert client.post(task + "/approve", json=consent).status_code == 403
    graph["2"]["inputs"]["filename_prefix"] = "changed"
    (tmp_path / "coast.json").write_text(json.dumps(graph))
    assert client.post(task + "/approve", headers=EDITOR, json=consent).is_error
    assert client.get(path).json()["tasks"]["scene1"]["attempts"] == 0
    # A battle shot uses the same pinned graph, source and editor-only consent path.
    board = (
        client.post(root + "/battle/plan", json={"world": "peaks"})
        .raise_for_status()
        .json()
    )
    beat = board["scenes"][1]
    beat.update(engine="comfy_api", profile="remote", source_id=image)
    board["scenes"] = [beat]
    client.post(
        root + "/battle/save", json={"revision": 0, "board": board}
    ).raise_for_status()
    battle = (
        client.post(
            root + "/battle/generate", json={"revision": 1, "request_id": str(uuid4())}
        )
        .raise_for_status()
        .json()["id"]
    )
    battle_path = root + "/workflows/" + battle
    wait(client, battle_path, "approval")
    battle_task = root + "/generation/" + battle + "/scene1"
    battle_quote = client.get(battle_task + "/quote").raise_for_status().json()
    assert battle_quote["uploads"] == [image] and battle_quote["estimated_usd"] == 1.25
    for term in ("Sorae", "Vey", "turquoise scarf", "peaks", "vault", beat["prompt"]):
        assert term in battle_quote["prompt"]
    assert client.post(battle_task + "/approve", headers=EDITOR, json=consent).is_error
    client.post(battle_path + "/control/cancel", json={}).raise_for_status()
    # Revoke the credential while a reviewed job waits for the media worker.
    # There must be no network request and no replay on resume.
    from reelio_core.resources import heavy_work

    consent["digest"] = client.get(task + "/quote").raise_for_status().json()["digest"]
    with heavy_work:
        client.post(task + "/approve", headers=EDITOR, json=consent).raise_for_status()
        client.put(
            "/api/models/remote/credential?version=2", headers=EDITOR, content=""
        ).raise_for_status()
    failed = wait(client, path, "failed")
    assert failed["tasks"]["scene1"]["attempts"] == 1
    assert not failed["tasks"]["scene1"]["approved"]
    assert not client.get("/api/models/usage").json()
    client.post(path + "/control/resume").raise_for_status()
    wait(client, path, "approval")
    client.post(path + "/control/cancel").raise_for_status()
    wait(client, path, "cancelled")


def test_pause_failure_retry_and_resume(studio, tmp_path, monkeypatch):
    from reelio_core.resources import heavy_work

    client, root, _, _ = studio
    body = dict(
        request_id=str(uuid4()),
        revision=0,
        scenes=[dict(workflow="intro", seconds=1, prompt="A new dawn")],
    )
    with heavy_work:
        run = (
            client.post(root + "/generation", json=body).raise_for_status().json()["id"]
        )
        path = root + "/workflows/" + run
        client.post(path + "/control/pause").raise_for_status()
        assert wait(client, path, "paused")["tasks"]["scene1"]["attempts"] == 0
    with monkeypatch.context() as patch:
        patch.setattr(app.state.gateway, "ffmpeg", str(tmp_path / "missing-ffmpeg"))
        client.post(path + "/control/resume").raise_for_status()
        failed = wait(client, path, "failed")
        assert failed["tasks"]["scene1"]["attempts"] == 2
    client.post(path + "/control/resume").raise_for_status()
    done = wait(client, path)["tasks"]["scene1"]
    assert done["attempts"] == 3 and done["artifact"]["duration_us"] == 1_000_000


def test_key_replacement_and_silent_model_input(studio, tmp_path):
    from reelio_gateway.generation_models import Shot
    from reelio_render.generation import prepare_upload

    client, root, _, video = studio
    source = tmp_path / "footage.mp4"
    shot = Shot(
        workflow="stylize", source_id=video, prompt="Study", seconds=1, offset_ms=500
    )
    clip = prepare_upload("ffmpeg", tmp_path, "REELIO_SOURCE", source, "video", shot)
    probe = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", clip]
        )
    )
    assert [s["codec_type"] for s in probe["streams"]] == ["video"]
    assert probe["streams"][0]["nb_frames"] == "24"

    def solid(color):
        data = subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=" + color + ":s=160x90",
                "-frames:v",
                "1",
                "-threads",
                "1",
                "-c:v",
                "png",
                "-f",
                "image2pipe",
                "-",
            ]
        )
        return (
            client.post(
                root + "/assets",
                params={"filename": color + ".png"},
                headers={"Content-Type": "application/octet-stream"},
                content=data,
            )
            .raise_for_status()
            .json()["id"]
        )

    scene = dict(
        workflow="replace",
        prompt="Red background",
        source_id=solid("lime"),
        background_id=solid("red"),
        seconds=1,
    )
    run = (
        client.post(
            root + "/generation",
            json=dict(request_id=str(uuid4()), revision=0, scenes=[scene]),
        )
        .raise_for_status()
        .json()["id"]
    )
    asset = wait(client, root + "/workflows/" + run)["tasks"]["scene1"]["artifact"][
        "asset_id"
    ]
    out = tmp_path / "keyed.mp4"
    out.write_bytes(
        client.get(root + "/assets/" + asset + "/content").raise_for_status().content
    )
    rgb = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            out,
            "-frames:v",
            "1",
            "-vf",
            "scale=1:1",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    assert rgb[0] > 230 and max(rgb[1:]) < 20


def test_installed_offline_graph(studio, tmp_path):
    """Opt-in only. Use an operator-provisioned offline ComfyUI graph and synthetic inputs."""
    import os
    from pathlib import Path

    graph = os.getenv("REELIO_TEST_OFFLINE_GRAPH")
    if not graph:
        pytest.skip(
            "Supply a trusted, installed offline API graph to run live inference"
        )
    client, root, image, video = studio
    (tmp_path / "offline.json").write_bytes(Path(graph).read_bytes())
    config = {
        "profiles": [
            dict(
                id="local",
                model="offline",
                provider="comfyui",
                capabilities=["video_generation"],
            )
        ]
    }
    client.put("/api/models?version=0", headers=EDITOR, json=config).raise_for_status()
    (profile,) = client.get("/api/generation/models").raise_for_status().json()
    assert not profile["problem"]
    kind = profile["source"]
    scene = dict(
        workflow={"video": "stylize", "image": "image", None: "text"}[kind],
        source_id={"video": video, "image": image, None: None}[kind],
        prompt="A lighthouse on the coast at sunset",
        engine="comfyui",
        profile="local",
        seconds=2,
    )
    body = dict(
        request_id=str(uuid4()),
        revision=0,
        scenes=[scene],
        continuity={"reference_id": image if profile["reference"] else None},
    )
    run = client.post(root + "/generation", json=body).raise_for_status().json()["id"]
    artifact = wait(client, root + "/workflows/" + run, timeout=720)["tasks"]["scene1"][
        "artifact"
    ]
    assert artifact["provider"] == "comfyui" and artifact["duration_us"] == 2_000_000
    assert client.get("/api/models/usage").json()[0]["status"] == "success"

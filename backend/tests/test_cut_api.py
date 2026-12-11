import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from time import monotonic, sleep
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from reelio_api.editing import get_export_jobs
from reelio_api.main import app
from reelio_api.projects import get_project_store
from reelio_core.cut import AddClip
from reelio_core.errors import EditConflict, StorageError
from reelio_core.models import MediaAsset, ProjectSettings
from reelio_core.store import ProjectStore
from reelio_render.jobs import ExportJobs


async def contents():
    yield b"source bytes"


@pytest.fixture
def local_project(tmp_path, monkeypatch):
    store = ProjectStore(tmp_path)
    project = store.create("Timeline project", ProjectSettings())
    asset = MediaAsset(filename="clip.mp4", kind="video", duration_us=2_000_000)
    monkeypatch.setattr("reelio_core.store.probe_media", lambda *_: asset)
    asyncio.run(store.import_media(project.id, asset.filename, contents()))
    return store, project, asset


@pytest.fixture
def editing_client(local_project, monkeypatch):
    store, project, asset = local_project
    manager = ExportJobs()
    monkeypatch.setitem(app.dependency_overrides, get_project_store, lambda: store)
    monkeypatch.setitem(app.dependency_overrides, get_export_jobs, lambda: manager)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        yield client, f"/api/projects/{project.id}", asset


def add(asset):
    return {"operation": "add", "asset_id": str(asset.id), "source_end_us": 1_000_000}


def test_api_edit_undo_redo_and_validation(editing_client):
    client, root, asset = editing_client
    path = root + "/timeline"
    assert client.get(path).json() == {"schema_version": 1, "tracks": []}
    assert client.get(path + "/state").json()["revision"] == 0
    assert client.post(path + "/undo", json={"revision": 0}).status_code == 409
    assert (
        client.post(
            path + "/edits", json={"revision": True, "edit": add(asset)}
        ).status_code
        == 422
    )
    assert (
        client.post(
            path + "/edits", json={"revision": 0, "edit": {"operation": "bad"}}
        ).status_code
        == 422
    )
    assert (
        client.post(
            path + "/edits",
            json={
                "revision": 0,
                "edit": {**add(asset), "timeline_start_us": 0.0},
            },
        ).status_code
        == 422
    )

    response = client.post(path + "/edits", json={"revision": 0, "edit": add(asset)})
    assert response.status_code == 200
    first = response.json()
    clip = first["timeline"]["tracks"][0]["clips"][0]
    assert first["revision"] == 1 and first["can_undo"] and not first["can_redo"]
    assert (
        client.post(
            path + "/edits", json={"revision": 0, "edit": add(asset)}
        ).status_code
        == 409
    )
    assert (
        client.post(
            path + "/edits",
            json={
                "revision": 1,
                "edit": {
                    "operation": "split",
                    "clip_id": clip["id"],
                    "timeline_time_us": 1_000_000,
                },
            },
        ).status_code
        == 422
    )
    assert client.get(path + "/state").json() == first
    undone = client.post(path + "/undo", json={"revision": 1}).json()
    assert (
        undone["revision"] == 2
        and undone["can_redo"]
        and undone["timeline"]["tracks"] == []
    )
    redone = client.post(path + "/redo", json={"revision": 2}).json()
    assert redone["revision"] == 3 and redone["timeline"] == first["timeline"]
    assert client.get(path).json() == redone["timeline"]


def test_history_persists_and_imports_do_not_replace_it(local_project, monkeypatch):
    store, initial, asset = local_project
    added = store.edit_timeline(initial.id, 0, AddClip(asset_id=asset.id))
    assert store.load(initial.id).updated_at > initial.updated_at
    assert ProjectStore(store.root).timeline_state(initial.id) == added

    extra = MediaAsset(filename="extra.png", kind="image")
    monkeypatch.setattr("reelio_core.store.probe_media", lambda *_: extra)
    asyncio.run(store.import_media(initial.id, extra.filename, contents()))
    reopened = ProjectStore(store.root)
    assert reopened.timeline_state(initial.id) == added
    undone = reopened.edit_timeline(initial.id, 1, "undo")
    assert undone.can_redo
    restarted = ProjectStore(store.root)
    assert restarted.edit_timeline(initial.id, 2, "redo").timeline == added.timeline
    assert restarted.load(initial.id).assets == (asset, extra)
    assert restarted.media_path(initial.id, asset.id).read_bytes() == b"source bytes"
    assert (store.root / str(initial.id) / "project.json").is_file()


def test_atomic_failure_and_concurrent_stale_revisions(local_project, monkeypatch):
    store, project, asset = local_project
    command = AddClip(asset_id=asset.id)

    def fail_replace(_self, _target):
        raise OSError("Simulated failure")

    with monkeypatch.context() as context:
        context.setattr(Path, "replace", fail_replace)
        with pytest.raises(StorageError):
            store.edit_timeline(project.id, 0, command)
    assert store.timeline_state(project.id).revision == 0
    assert not list((store.root / str(project.id)).glob("*.tmp"))
    barrier = Barrier(2)

    def concurrent_edit():
        barrier.wait(timeout=5)
        try:
            return store.edit_timeline(project.id, 0, command).revision
        except EditConflict:
            return 0

    with ThreadPoolExecutor(max_workers=2) as executor:
        calls = [executor.submit(concurrent_edit) for _ in range(2)]
    assert sorted(call.result() for call in calls) == [0, 1]
    assert len(store.timeline_state(project.id).timeline.tracks[0].clips) == 1


def test_export_job_runs_off_request_thread_and_serves_only_ready_project_output(
    editing_client, monkeypatch
):
    client, root, asset = editing_client
    started, finish = Event(), Event()
    captured = []

    def render(plan, resolve, output, _executable):
        captured.append(plan)
        assert resolve(asset.id).read_bytes() == b"source bytes"
        started.set()
        assert finish.wait(timeout=5)
        output.write_bytes(b"test-video")

    monkeypatch.setattr("reelio_render.jobs.render_mp4", render)
    assert client.post(root + "/exports", json={"revision": 0}).status_code == 422
    result = client.post(
        root + "/timeline/edits", json={"revision": 0, "edit": add(asset)}
    ).json()
    clip = result["timeline"]["tracks"][0]["clips"][0]
    response = client.post(root + "/exports", json={"revision": 1})
    assert response.status_code == 202
    job = response.json()
    job_path = root + f"/exports/{job['id']}"
    try:
        assert started.wait(timeout=2)
        assert client.get("/api/health").json() == {"status": "ok"}
        assert client.get(job_path).json()["status"] == "running"
        assert client.get(job_path + "/video").status_code == 409
        assert (
            client.get(f"/api/projects/{uuid4()}/exports/{job['id']}").status_code
            == 404
        )
        moved = client.post(
            root + "/timeline/edits",
            json={
                "revision": 1,
                "edit": {
                    "operation": "move",
                    "clip_id": clip["id"],
                    "timeline_start_us": 500_000,
                },
            },
        )
        assert moved.json()["revision"] == 2
        assert captured[0].segments[0].start_frame == 0
        assert client.post(root + "/exports", json={"revision": 2}).status_code == 409
    finally:
        finish.set()
    finished = wait_for_export(client, job_path)
    assert finished["status"] == "succeeded" and finished["revision"] == 1
    video = client.get(job_path + "/video", headers={"Range": "bytes=0-3"})
    assert video.status_code == 206
    assert video.headers["Content-Type"] == "video/mp4"
    assert video.content == b"test"


def wait_for_export(client, job_path):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        job = client.get(job_path).json()
        if job["status"] in {"failed", "succeeded", "cancelled"}:
            return job
        sleep(0.02)
    pytest.fail("The export did not finish")


def test_export_failure_is_visible_in_job_status(editing_client, tmp_path):
    client, root, asset = editing_client
    app.dependency_overrides[get_export_jobs]().ffmpeg = str(
        tmp_path / "missing-ffmpeg"
    )
    client.post(root + "/timeline/edits", json={"revision": 0, "edit": add(asset)})
    response = client.post(root + "/exports", json={"revision": 1})
    job_path = root + f"/exports/{response.json()['id']}"
    job = wait_for_export(client, job_path)
    assert job["status"] == "failed" and "Install FFmpeg" in job["error"]
    assert client.get(job_path + "/video").status_code == 409


def test_motion_preview_reuses_export_status_at_lower_resolution(
    editing_client, monkeypatch
):
    client, root, asset = editing_client
    assert (
        client.post(
            root + "/timeline/edits", json={"revision": 0, "edit": add(asset)}
        ).status_code
        == 200
    )
    title = client.post(
        root + "/motion/presets",
        json={
            "revision": 1,
            "preset": "cinematic_title",
            "start_us": 0,
            "end_us": 900_000,
            "text": "Preview",
        },
    )
    assert title.status_code == 201
    assert (
        client.post(root + "/motion/preview", json={"revision": 1}).status_code == 409
    )

    def render(plan, resolve, output, _executable, *, progress):
        assert (plan.resolution.width, plan.resolution.height) == (640, 360)
        assert plan.motion.elements[0].properties.text == "Preview"
        assert resolve(asset.id).read_bytes() == b"source bytes"
        progress("Rendering motion graphics", 55)
        output.write_bytes(b"motion-preview")

    monkeypatch.setattr("reelio_render.jobs.render_mp4", render)
    response = client.post(root + "/motion/preview", json={"revision": 2})
    assert response.status_code == 202 and response.json()["preview"]
    path = root + f"/exports/{response.json()['id']}"
    assert wait_for_export(client, path)["progress"] == 100
    assert client.get(path + "/video").content == b"motion-preview"
    assert client.get(root + "/exports").status_code == 404


def test_cinematic_intro_checks_revision_and_is_undoable(editing_client):
    client, root, asset = editing_client
    client.post(root + "/timeline/edits", json={"revision": 0, "edit": add(asset)})
    path = root + "/skills/cinematic-intro"
    assert (
        client.post(path, json={"revision": 0, "title": "Opening"}).status_code == 409
    )
    response = client.post(path, json={"revision": 1, "title": "Opening"})
    assert response.status_code == 200
    assert response.json()["revision"] == 2
    timeline = client.get(root + "/timeline/state").json()["timeline"]
    assert timeline["motion"][0]["properties"]["text"] == "Opening"
    assert timeline["motion"][0]["end_us"] == 1_000_000
    undone = client.post(root + "/timeline/undo", json={"revision": 2}).json()
    assert not undone["timeline"].get("motion")
    assert undone["timeline"]["tracks"][0]["clips"] == timeline["tracks"][0]["clips"]


def test_cancel_export_removes_output_and_releases_worker(editing_client, monkeypatch):
    client, root, asset = editing_client
    started, finish = Event(), Event()

    def render(_plan, _resolve, output, _executable):
        started.set()
        assert finish.wait(timeout=5)
        output.write_bytes(b"test-video")

    monkeypatch.setattr("reelio_render.jobs.render_mp4", render)
    client.post(root + "/timeline/edits", json={"revision": 0, "edit": add(asset)})
    job = client.post(root + "/exports", json={"revision": 1}).json()
    path = root + "/exports/" + job["id"]
    try:
        assert started.wait(timeout=2)
        assert client.post(path + "/cancel").status_code == 200
    finally:
        finish.set()
    assert wait_for_export(client, path)["status"] == "cancelled"
    assert client.get(path + "/video").status_code == 409
    retry = client.post(root + "/exports", json={"revision": 1})
    assert retry.status_code == 202
    assert (
        wait_for_export(client, root + "/exports/" + retry.json()["id"])["status"]
        == "succeeded"
    )


def test_source_proxy_uses_asset_and_reuses_output_after_edits(
    editing_client, monkeypatch
):
    client, root, asset = editing_client
    rendered = []

    def render(plan, _resolve, output, _executable):
        rendered.append(plan)
        output.write_bytes(b"proxy-video")

    monkeypatch.setattr("reelio_render.jobs.render_mp4", render)
    proxy_path = root + f"/assets/{asset.id}/proxy"
    response = client.post(proxy_path, json={"revision": 0, "mode": "eco"})
    assert response.status_code == 202
    job = response.json()
    assert job["source_asset_id"] == str(asset.id)
    assert (
        wait_for_export(client, root + "/exports/" + job["id"])["status"] == "succeeded"
    )
    assert rendered[0].resolution.width == 640
    assert rendered[0].segments[0].source_duration_us == 2_000_000

    client.post(root + "/timeline/edits", json={"revision": 0, "edit": add(asset)})
    cached = client.post(proxy_path, json={"revision": 1, "mode": "eco"}).json()
    assert cached["id"] == job["id"] and len(rendered) == 1
    assert client.get(root + "/exports").status_code == 404


def test_audio_preview_keeps_mix_and_skips_motion_and_can_cancel(
    editing_client, monkeypatch
):
    client, root, asset = editing_client
    first = client.post(
        root + "/timeline/edits", json={"revision": 0, "edit": add(asset)}
    )
    assert first.status_code == 200
    skill = client.post(
        root + "/skills/cinematic-intro",
        json={
            "revision": 1,
            "title": "Opening",
            "audio": {"sound_effects": True},
        },
    )
    assert skill.status_code == 200
    timeline = client.get(root + "/timeline/state").json()["timeline"]
    assert (
        timeline["motion"]
        and timeline["audio"]["tracks"][0]["clips"][0]["sound"] == "whoosh"
    )
    started, finish = Event(), Event()

    def render(plan, _, output, executable):
        assert plan.audio.tracks and plan.motion is None and not plan.text
        assert plan.resolution.width == 160
        started.set()
        assert finish.wait(timeout=4)
        output.write_bytes(b"preview")

    monkeypatch.setattr("reelio_render.jobs.render_mp4", render)
    response = client.post(root + "/audio/preview", json={"revision": 2})
    job = response.json()
    assert response.status_code == 202 and job["audio_preview"] and job["preview"]
    path = root + "/exports/" + job["id"]
    try:
        assert started.wait(timeout=2)
        assert client.post(path + "/cancel").status_code == 200
    finally:
        finish.set()
    assert wait_for_export(client, path)["status"] == "cancelled"
    assert client.get(path + "/video").status_code == 409
    undone = client.post(root + "/timeline/undo", json={"revision": 2}).json()[
        "timeline"
    ]
    assert "audio" not in undone and "motion" not in undone

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from reelio_api.main import app
from reelio_api.projects import get_project_store
from reelio_core.store import ProjectStore

BINARY_HEADERS = {"Content-Type": "application/octet-stream"}


@pytest.fixture
def project_client(tmp_path, monkeypatch):
    store = ProjectStore(tmp_path / "projects")
    monkeypatch.setitem(app.dependency_overrides, get_project_store, lambda: store)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        yield client, store


def test_create_list_load_and_get_timeline(project_client):
    client, _store = project_client
    assert client.get("/api/projects").json() == []

    response = client.post(
        "/api/projects",
        json={
            "name": "  Test project  ",
            "settings": {
                "resolution": {"width": 1280, "height": 720},
                "frame_rate": {"numerator": 30000, "denominator": 1001},
            },
        },
    )
    assert response.status_code == 201
    project = response.json()
    assert project["name"] == "Test project"
    assert project["schema_version"] == 1
    assert project["assets"] == []
    assert project["created_at"] == project["updated_at"]
    assert project["settings"]["resolution"] == {"width": 1280, "height": 720}
    assert project["settings"]["frame_rate"] == {
        "numerator": 30000,
        "denominator": 1001,
    }

    project_path = f"/api/projects/{project['id']}"
    assert client.get(project_path).json() == project
    assert client.get(f"{project_path}/timeline").json() == {
        "schema_version": 1,
        "tracks": [],
    }
    summary = client.get("/api/projects").json()[0]
    assert set(summary) == {"id", "name", "schema_version", "created_at", "updated_at"}
    assert summary["id"] == project["id"]


def test_import_api_updates_project_only(project_client, ffprobe, wav_bytes):
    client, store = project_client
    store.ffprobe = ffprobe
    project = client.post("/api/projects", json={"name": "Media project"}).json()
    project_path = f"/api/projects/{project['id']}"

    response = client.post(
        f"{project_path}/assets",
        params={"filename": "audio & sound.wav"},
        content=wav_bytes,
        headers=BINARY_HEADERS,
    )
    assert response.status_code == 201
    asset = response.json()
    assert asset["filename"] == "audio & sound.wav"
    assert asset["duration_us"] == 250_000
    assert asset["has_audio"] is True
    updated = client.get(project_path).json()
    assert updated["assets"] == [asset]
    assert updated["timeline"] == project["timeline"]
    assert updated["updated_at"] > project["updated_at"]


def test_api_rejects_invalid_inputs(project_client, ffprobe, wav_bytes, monkeypatch):
    client, store = project_client
    store.ffprobe = ffprobe
    assert client.post("/api/projects", json={"name": "   "}).status_code == 422
    assert (
        client.post("/api/projects", json={"name": "Valid", "path": "/tmp"}).status_code
        == 422
    )
    assert client.get("/api/projects/not-a-uuid").status_code == 422
    assert client.get(f"/api/projects/{uuid4()}").status_code == 404

    project = client.post("/api/projects", json={"name": "Validation"}).json()
    project_path = f"/api/projects/{project['id']}"
    path = f"{project_path}/assets"
    assert (
        client.post(
            path, params={"filename": "media.wav"}, content=wav_bytes
        ).status_code
        == 415
    )
    for filename, data in (
        ("../outside.wav", wav_bytes),
        ("invalid.mp4", b"bad"),
        ("a.wav", b""),
    ):
        response = client.post(
            path, params={"filename": filename}, content=data, headers=BINARY_HEADERS
        )
        assert response.status_code == 422

    monkeypatch.setattr("reelio_core.store.MAX_MEDIA_BYTES", 10)
    response = client.post(
        path,
        params={"filename": "media.wav"},
        content=wav_bytes,
        headers=BINARY_HEADERS,
    )
    assert response.status_code == 413
    assert client.get(project_path).json() == project


def test_import_can_report_missing_ffprobe(project_client, tmp_path, wav_bytes):
    client, store = project_client
    store.ffprobe = str(tmp_path / "no-ffprobe")
    project = client.post("/api/projects", json={"name": "Dependency"}).json()
    response = client.post(
        f"/api/projects/{project['id']}/assets",
        params={"filename": "media.wav"},
        content=wav_bytes,
        headers=BINARY_HEADERS,
    )
    assert response.status_code == 503
    assert "Install FFprobe" in response.json()["detail"]
    assert client.get("/api/health").json() == {"status": "ok"}

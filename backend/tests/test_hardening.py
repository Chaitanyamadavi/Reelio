import asyncio
import os
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.routing import Mount
from starlette.staticfiles import StaticFiles

from reelio_api.main import app
from reelio_api.projects import get_project_store
from reelio_api.security import LocalBoundary
from reelio_capture.network import CaptureProxy
from reelio_core.capture import CaptureRequest, Navigate, request_origins
from reelio_core.cut import AddClip
from reelio_core.errors import InvalidMedia, StorageError
from reelio_core.models import ProjectSettings
from reelio_core.probe import _extract_metadata
from reelio_core.store import ProjectStore
from reelio_mcp.client import ReelioClient


@pytest.fixture
def local(monkeypatch, tmp_path):
    store = ProjectStore(tmp_path / "projects")
    monkeypatch.setitem(app.dependency_overrides, get_project_store, lambda: store)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        yield client, store


@pytest.mark.parametrize(
    ("headers", "code"),
    (
        ({"Host": "fixture.invalid"}, 400),
        ({"Origin": "https://fixture.invalid"}, 403),
        ({"Origin": "null"}, 403),
        ({"Sec-Fetch-Site": "cross-site"}, 403),
        ({"Sec-Fetch-Site": "same-site"}, 403),
    ),
)
def test_browser_boundary_rejects_foreign_requests_before_writes(local, headers, code):
    client, store = local
    response = client.post("/api/projects", json={"name": "Fixture"}, headers=headers)
    assert response.status_code == code
    assert store.list_projects() == []
    assert "access-control-allow-origin" not in response.headers
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"


def test_same_origin_editor_and_redacted_diagnostics(local):
    client, store = local
    headers = {"Origin": "http://127.0.0.1", "Sec-Fetch-Site": "same-origin"}
    response = client.post("/api/projects", json={"name": "Fixture"}, headers=headers)
    assert response.status_code == 201
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    report = client.get("/api/diagnostics?download=true", headers=headers)
    assert report.status_code == 200
    assert str(store.root) not in report.text
    assert "Fixture" not in report.text
    assert report.headers["content-disposition"].startswith("attachment")
    assert report.json()["schema_version"] == 1


def test_declared_and_chunked_http_body_limit(local):
    client, store = local
    declared = client.post(
        "/api/projects", headers={"Content-Length": "999999999"}, content=b"{}"
    )
    assert declared.status_code == 413

    def chunks():
        for _ in range(5):
            yield b" " * (1024**2)

    result = client.post(
        "/api/projects", content=chunks(), headers={"Content-Type": "application/json"}
    )
    assert result.status_code == 413
    assert store.list_projects() == []


def test_capture_blocks_reelio_service_ports(monkeypatch):
    from reelio_core.capture import validate_plan

    monkeypatch.setenv("UVICORN_PORT", "8088")
    monkeypatch.setenv("REELIO_CAPTURE_DEV_ORIGINS", "http://127.0.0.1:8088")
    with pytest.raises(ValueError, match="separate fixture port"):
        validate_plan(CaptureRequest(url="http://127.0.0.1:8088/"))


def test_capture_proxy_allows_only_authored_origins():
    body = CaptureRequest(
        url="https://first.example/guide",
        steps=(Navigate(operation="navigate", url="https://second.example/feature"),),
    )
    proxy = CaptureProxy(None, request_origins(body, None))
    assert proxy.target("https://first.example/image.png") == (
        "https",
        "first.example",
        443,
    )
    assert proxy.target("https://second.example/assets/theme.css") == (
        "https",
        "second.example",
        443,
    )
    with pytest.raises(ValueError, match="no approval"):
        proxy.target("https://third.example/logo.png")
    with pytest.raises(ValueError, match="blocked"):
        proxy.target("http://127.0.0.1/")


def test_probe_rejects_excessive_picture_dimensions():
    probe = {
        "streams": [
            {"codec_type": "video", "codec_name": "png", "width": 8192, "height": 8192}
        ],
        "format": {"format_name": "png_pipe"},
    }
    with pytest.raises(InvalidMedia, match="source bounds"):
        _extract_metadata(probe, "oversized.png")


def test_verified_content_type_and_asset_integrity(local, ffprobe, wav_bytes):
    client, store = local
    project = client.post("/api/projects", json={"name": "Fixture"}).json()["id"]
    base = f"/api/projects/{project}"
    response = client.post(
        base + "/assets?filename=mislabelled.png",
        content=wav_bytes,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 201, response.text
    asset = response.json()
    assert (
        client.get(f"{base}/assets/{asset['id']}/content").headers["content-type"]
        == "audio/wav"
    )
    assert client.get(f"{base}/integrity").json()["valid"]
    path = store.media_path(UUID(project), UUID(asset["id"]))
    path.write_bytes(wav_bytes + b"changed")
    integrity = client.get(f"{base}/integrity").json()
    assert not integrity["valid"] and "differs" in integrity["issues"][0]


def test_unreadable_manifest_isolated_from_other_projects(local):
    client, store = local
    valid = store.create("Available", ProjectSettings())
    corrupt = store.create("Corrupt", ProjectSettings())
    (store.root / str(corrupt.id) / "project.json").write_bytes(b"interrupted snapshot")
    listed = client.get("/api/projects").json()
    assert [item["id"] for item in listed] == [str(valid.id)]
    assert not client.get(f"/api/projects/{corrupt.id}/integrity").json()["valid"]


def test_atomic_write_failure_keeps_original_project(
    tmp_path, ffprobe, wav_bytes, monkeypatch
):
    store = ProjectStore(tmp_path / "projects")
    project = store.create("Fixture", ProjectSettings())
    source = tmp_path / "fixture.wav"
    source.write_bytes(wav_bytes)
    (asset,) = store.import_generated(project.id, (source,), lambda: None)
    previous = (store.root / str(project.id) / "project.json").read_bytes()

    def disk_full(_fd):
        raise OSError(28, "Test storage exhausted")

    monkeypatch.setattr("reelio_core.store.os.fsync", disk_full)
    with pytest.raises(StorageError, match="save"):
        store.edit_timeline(
            project.id, 0, AddClip(asset_id=asset.id, source_end_us=200_000)
        )
    assert store.project_snapshot(project.id).revision == 0
    assert (store.root / str(project.id) / "project.json").read_bytes() == previous


@pytest.mark.skipif(os.name != "posix", reason="POSIX storage lease")
def test_writer_lease_cleanup_and_retention(tmp_path):
    store = ProjectStore(tmp_path)
    project = store.create("Fixture", ProjectSettings())
    directory = store.exports_directory(project.id)
    directory.mkdir()
    abandoned = directory / ".render-deadbeef"
    abandoned.mkdir()
    unexpected = directory / ".render-user-owned"
    unexpected.mkdir()
    final = directory / f"{uuid4()}.mp4"
    final.write_bytes(b"fixture")
    os.utime(abandoned, (500, 500))
    stash = tmp_path / "external"
    stash.mkdir()
    (directory / ".render-12345678").symlink_to(stash, target_is_directory=True)
    with store.lease():
        with pytest.raises(StorageError, match="already owns"):
            with ProjectStore(tmp_path).lease():
                pytest.fail("A second writer acquired the active lease")
        assert store.sweep_temporary(age_seconds=300, now=900) == 1
    assert (
        final.exists()
        and unexpected.exists()
        and stash.exists()
        and not abandoned.exists()
    )


def test_scoped_mcp_transport_checks_project_before_io():
    class NoNetwork:
        def stream(self, *args, **kwargs):
            pytest.fail("Denied operation reached the network")

    from mcp.server.fastmcp.exceptions import ToolError

    allowed, unrelated = uuid4(), uuid4()
    client = ReelioClient(NoNetwork(), (), frozenset({allowed}))
    client.check_scope(f"/api/projects/{allowed}/timeline/state")
    client.check_scope("/api/health")
    with pytest.raises(ToolError, match="outside"):
        asyncio.run(client.request(dict, "GET", f"/{unrelated}/snapshot"))
    with pytest.raises(ToolError, match="outside"):
        asyncio.run(client.request(dict, "GET", "/profiles", base="/api/director"))


def test_director_only_launcher_hides_direct_edit_tools():
    from mcp.server.fastmcp.exceptions import ToolError

    from reelio_mcp.server import create_server

    async def exercise():
        server = create_server(
            "http://127.0.0.1:8000",
            project_scope=frozenset({uuid4()}),
            director_only=True,
        )
        names = {tool.name for tool in await server.list_tools()}
        assert "create_editing_plan" in names
        assert "add_clip" not in names
        with pytest.raises(ToolError, match="only authorizes Director"):
            await server.call_tool("add_clip", {})

    asyncio.run(exercise())


def test_packaged_editor_gets_document_directives(tmp_path):
    (tmp_path / "index.html").write_text("<html><title>Reelio fixture</title></html>")
    (tmp_path / "entry.js").write_text("export {};")
    fixture = Starlette(
        routes=[Mount("/", app=StaticFiles(directory=tmp_path, html=True))]
    )
    fixture.add_middleware(LocalBoundary)
    with TestClient(fixture, base_url="http://127.0.0.1") as client:
        page = client.get("/")
        js = client.get("/entry.js")
    assert page.status_code == 200
    policy = set(page.headers["content-security-policy"].split("; "))
    assert "script-src 'self'" in policy
    assert "frame-ancestors 'none'" in policy
    assert "object-src 'none'" in policy
    assert "base-uri 'none'" in policy
    assert "media-src 'self' blob:" in policy
    assert "camera=()" in page.headers["permissions-policy"]
    assert js.status_code == 200 and "content-security-policy" not in js.headers
    assert js.headers["x-content-type-options"] == "nosniff"

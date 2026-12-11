import asyncio
import socket
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from reelio_api.main import app
from reelio_api.projects import get_project_store
from reelio_capture.browser import run_capture
from reelio_capture.jobs import CaptureJobs
from reelio_capture.network import resolve
from reelio_core.capture import (
    CaptureRequest,
    Recording,
    Screenshot,
    Target,
    Viewport,
    Wait,
    validate_plan,
)
from reelio_core.errors import EditConflict, InvalidEdit
from reelio_core.models import ProjectSettings
from reelio_core.resources import heavy_work
from reelio_core.store import ProjectStore
from reelio_render.errors import RenderFailed

FIXTURE = Path(__file__).resolve().parents[1] / "reelio_capture" / "fixture.html"


@asynccontextmanager
async def fixture_site(monkeypatch):
    state = {"cookies": [], "hits": []}

    async def serve(reader, writer):
        try:
            header = (await reader.readuntil(b"\r\n\r\n")).decode()
            path = header.split(" ", 2)[1]
            state["hits"].append(path)
            if path == "/redirect":
                writer.write(
                    b"HTTP/1.1 302 Found\r\nLocation: /product\r\nSet-Cookie: fixture=1; Path=/\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                )
            elif path == "/blocked":
                writer.write(
                    b"HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:1/hidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                )
            else:
                if path == "/product":
                    state["cookies"].append("Cookie:" in header or "cookie:" in header)
                body = FIXTURE.read_bytes()
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nSet-Cookie: fixture=1; Path=/\r\nConnection: close\r\nContent-Length: "
                    + str(len(body)).encode()
                    + b"\r\n\r\n"
                    + body
                )
            await writer.drain()
        finally:
            writer.close()

    try:
        server = await asyncio.start_server(serve, "127.0.0.1", 0)
    except OSError:
        pytest.skip("Loopback binding is unavailable.")
    url = "http://127.0.0.1:" + str(server.sockets[0].getsockname()[1])
    monkeypatch.setenv("REELIO_CAPTURE_DEV_ORIGINS", url)
    async with server:
        yield url, state


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "http://127.0.0.1",
        "http://0.0.0.0",
        "http://169.254.169.254",
        "https://localhost",
        "https://[::1]",
        "https://[::ffff:127.0.0.1]",
        "https://example.org:8443",
        "https://user:pass@example.org",
    ],
)
def test_public_capture_rejects_private_or_invalid_urls(url, monkeypatch):
    monkeypatch.delenv("REELIO_CAPTURE_DEV_ORIGINS", raising=False)
    with pytest.raises(ValueError):
        validate_plan(CaptureRequest(url=url))


def test_dns_policy_rejects_mixed_public_and_private_answers(monkeypatch):
    async def check():
        async def addresses(*args, **kwargs):
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, 443))
                for ip in ("1.1.1.1", "127.0.0.1")
            ]

        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", addresses)
        with pytest.raises(ValueError, match="blocked"):
            await resolve("fixture.example", 443, False)

    asyncio.run(check())


def test_limits_and_narrow_development_origin(monkeypatch):
    monkeypatch.setenv("REELIO_CAPTURE_DEV_ORIGINS", "http://127.0.0.1:8888")
    assert validate_plan(CaptureRequest(url="http://127.0.0.1:8888/product"))
    with pytest.raises(ValueError):
        validate_plan(CaptureRequest(url="http://127.0.0.1:8889/product"))
    with pytest.raises(ValidationError):
        Viewport(preset="custom", width=2500, height=600)
    with pytest.raises(ValidationError):
        CaptureRequest(
            url="https://example.org",
            steps=tuple(Screenshot(operation="screenshot") for _ in range(7)),
        )
    with pytest.raises(ValidationError):
        CaptureRequest.model_validate(
            {
                "url": "https://example.org",
                "steps": [{"operation": "evaluate", "script": "ignored"}],
            }
        )


def test_capture_approval_single_use_shared_slot_and_cancellation(
    tmp_path, monkeypatch
):
    store = ProjectStore(tmp_path)
    project = store.create("Web", ProjectSettings())
    app.dependency_overrides[get_project_store] = lambda: store
    try:
        with TestClient(app, base_url="http://127.0.0.1") as client:
            response = client.post(
                f"/api/projects/{project.id}/scenes/capture/approvals",
                json={"url": "https://example.org"},
            )
            assert response.status_code == 422
    finally:
        app.dependency_overrides.clear()
    jobs = CaptureJobs()
    captured = []

    async def keep_busy(request, work, ffmpeg, report):
        captured.append(work)
        report("Fixture", 50)
        (work / "temporary.png").write_bytes(b"temporary")
        await asyncio.Event().wait()

    monkeypatch.setattr("reelio_capture.jobs.run_capture", keep_busy)
    with pytest.raises(InvalidEdit, match="Approve"):
        jobs.start(store, project.id, uuid4(), "screenshot")
    approval = jobs.approve(
        store, project.id, CaptureRequest(url="https://example.org")
    )
    with pytest.raises(InvalidEdit, match="different"):
        jobs.start(store, project.id, approval, "record")
    with heavy_work, pytest.raises(EditConflict, match="processing"):
        jobs.start(store, project.id, approval, "screenshot")
    job = jobs.start(store, project.id, approval, "screenshot")
    with pytest.raises(InvalidEdit, match="Approve"):
        jobs.start(store, project.id, approval, "screenshot")
    deadline = monotonic() + 5
    while not captured and monotonic() < deadline:
        sleep(0.03)
    assert captured
    jobs.cancel(project.id, job.id)
    jobs.shutdown()
    assert jobs.get(project.id, job.id).status == "cancelled"
    assert not captured[0].exists()
    assert not store.load(project.id).assets


def test_playwright_fixture_screenshot_recording_and_context_isolation(
    tmp_path, monkeypatch, ffprobe
):
    pytest.importorskip("playwright.async_api")

    async def check():
        async with fixture_site(monkeypatch) as (url, state):
            screenshot_dir = tmp_path / "screenshot"
            screenshot_dir.mkdir()
            paths, brand = await run_capture(
                CaptureRequest(
                    url=url + "/redirect",
                    kind="element",
                    viewport=Viewport(preset="mobile"),
                    steps=(Screenshot(operation="screenshot", selector="#feature"),),
                ),
                screenshot_dir,
                "ffmpeg",
                lambda *_: None,
            )
            assert len(paths) == 1 and paths[0].read_bytes().startswith(b"\x89PNG")
            assert "#6549CD" in brand.colours and "DejaVu Sans" in brand.fonts
            record_dir = tmp_path / "record"
            record_dir.mkdir()
            paths, _ = await run_capture(
                CaptureRequest(
                    url=url + "/product",
                    kind="record",
                    steps=(
                        Recording(
                            operation="record",
                            duration_ms=1400,
                            actions=(
                                Target(operation="click", selector="#toggle"),
                                Wait(operation="wait", ms=250),
                            ),
                        ),
                    ),
                ),
                record_dir,
                "ffmpeg",
                lambda *_: None,
            )
            from reelio_core.probe import probe_media

            asset = probe_media(paths[0], paths[0].name, ffprobe)
            assert (
                asset.kind == "video" and abs(asset.duration_us - 1_400_000) < 100_000
            )
            # The redirect request can set a cookie; the new capture starts fresh.
            assert state["cookies"] == [True, False]
            with pytest.raises(RenderFailed, match="blocked"):
                await run_capture(
                    CaptureRequest(url=url + "/blocked"),
                    record_dir,
                    "ffmpeg",
                    lambda *_: None,
                )

    asyncio.run(check())

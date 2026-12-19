"""Exercise workflow restart and approvals on a disposable Reelio instance."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from uuid import uuid4

import httpx
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def instance(folder):
    with (folder / "api.log").open("w+") as log:
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "reelio_api.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                "0",
                "--no-access-log",
            ],
            cwd=ROOT / "backend",
            env={
                **os.environ,
                "REELIO_PROJECTS_DIR": str(folder / "projects"),
                "REELIO_FRONTEND_DIR": str(ROOT / "frontend/dist"),
            },
            stdout=log,
            stderr=log,
        )
        try:
            deadline = monotonic() + 15
            while monotonic() < deadline:
                text = (folder / "api.log").read_text()
                match = re.search(r"http://127\.0\.0\.1:\d+", text)
                if match:
                    with httpx.Client(base_url=match[0], trust_env=False) as api:
                        yield api, server
                    return
                if server.poll() is not None:
                    break
                sleep(0.1)
            raise RuntimeError(text)
        finally:
            if server.poll() is None:
                server.terminate()
                server.wait(timeout=15)


def submit(api, source):
    project = (
        api.post(
            "/api/projects",
            json={
                "name": "Restart fixture",
                "settings": {"resolution": {"width": 640, "height": 360}},
            },
        )
        .raise_for_status()
        .json()["id"]
    )
    base = f"/api/projects/{project}"
    data = source.read_bytes()
    uploads = base + "/clipping/uploads"
    identifier = (
        api.post(uploads, json={"filename": source.name, "size": len(data)})
        .raise_for_status()
        .json()["id"]
    )
    api.patch(f"{uploads}/{identifier}?offset=0", content=data).raise_for_status()
    tasks = []
    for action in [
        {"kind": "import", "upload_id": identifier},
        {"kind": "analyze"},
        {"kind": "select", "duration_us": 4_000_000},
        {"kind": "edit"},
        {"kind": "render"},
        {"kind": "export"},
    ]:
        tasks.append(
            {
                "id": action["kind"],
                "needs": [tasks[-1]["id"]] if tasks else [],
                "action": action,
            }
        )
    body = {
        "name": "Recovery demo",
        "request_id": str(uuid4()),
        "revision": 0,
        "tasks": tasks,
    }
    path = base + "/workflows"
    run = api.post(path, json=body).raise_for_status().json()
    assert api.post(path, json=body).json()["id"] == run["id"]
    return project, path + "/" + run["id"]


def inspector(page, api, project):
    page.goto(f"{api.base_url}/#editor/{project}/manual")
    page.get_by_role("button", name="Workflows", exact=True).click(timeout=10000)
    return page.get_by_role("dialog", name="Production workflows")


def verify(folder, chrome, output):
    source = folder / "source.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:rate=30:duration=5",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=5",
            "-threads",
            "2",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            source,
        ],
        check=True,
    )
    if not (ROOT / "frontend/dist/index.html").is_file():
        raise RuntimeError("Run npm run build before this check.")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, headless=True)
        page = browser.new_page()
        page.set_default_timeout(20000)
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        with instance(folder) as (api, server):
            project, path = submit(api, source)
            dialog = inspector(page, api, project)
            dialog.get_by_role("button", name="Approve edit timeline").click()
            deadline = monotonic() + 10
            while True:
                before = api.get(path).raise_for_status().json()
                render = before["tasks"]["render"]
                if render["status"] == "running" and (
                    render["progress"] > 0
                    or render["message"] == "Preparing video and audio"
                ):
                    break
                assert monotonic() < deadline, before
                sleep(0.01)
            server.kill()
            server.wait(timeout=10)
            completed = {
                k: v for k, v in before["tasks"].items() if v["status"] == "succeeded"
            }
            assert list(completed) == ["import", "analyze", "select", "edit"]
            print(
                "Stopped test API during preview. Completed:",
                list(completed),
                flush=True,
            )
        with instance(folder) as (api, _):
            restored = api.get(path).raise_for_status().json()
            assert restored["status"] == "interrupted", restored
            dialog = inspector(page, api, project)
            dialog.get_by_role("button", name="Resume").click()
            approve = dialog.get_by_role(
                "button", name="Approve export MP4", exact=False
            )
            expect(approve).to_be_visible(timeout=30000)
            expect(dialog.get_by_label("Workflow preview")).to_be_visible()
            approve.click()
            link = dialog.get_by_role("link", name="Download MP4")
            expect(link).to_be_visible(timeout=30000)
            final = api.get(path).raise_for_status().json()
            assert final["status"] == "succeeded", final
            assert all(final["tasks"][key] == item for key, item in completed.items())
            attempts = {k: v["attempts"] for k, v in final["tasks"].items()}
            assert attempts == {
                "import": 1,
                "analyze": 1,
                "select": 1,
                "edit": 1,
                "render": 2,
                "export": 1,
            }
            snapshot = api.get(f"/api/projects/{project}/snapshot").json()
            assert snapshot["revision"] == 1 and len(snapshot["project"]["assets"]) == 1
            assert len(snapshot["project"]["timeline"]["tracks"][0]["clips"]) == 1
            events = api.get(path + "/events").json()
            assert any(e["status"] == "interrupted" for e in events)
            destination = output / "workflow.mp4"
            destination.write_bytes(
                api.get(link.get_attribute("href")).raise_for_status().content
            )
            checksum = hashlib.sha256(destination.read_bytes()).hexdigest()
            assert checksum == final["tasks"]["export"]["artifact"]["sha256"]
            assert not errors, errors
            browser.close()
        with instance(folder) as (api, _):
            assert (
                api.get(path + "/tasks/export/video").raise_for_status().content
                == destination.read_bytes()
            )
    probe = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-of",
                "json",
                "-show_entries",
                "stream=width,height,avg_frame_rate,nb_frames,codec_name:format=duration",
                destination,
            ]
        )
    )
    video, audio = probe["streams"]
    assert (
        video["width"],
        video["height"],
        video["avg_frame_rate"],
        video["nb_frames"],
    ) == (640, 360, "30/1", "120")
    assert (
        video["codec_name"] == "h264"
        and audio["codec_name"] == "aac"
        and float(probe["format"]["duration"]) == 4
    )
    subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", destination, "-f", "null", "-"],
        check=True,
    )
    report = {
        "attempts": attempts,
        "interrupted_during": render,
        "after_restart": restored["status"],
        "checkpoints_before": completed,
        "tasks_after": final["tasks"],
        "sha256": checksum,
        "revision": snapshot["revision"],
        "probe": probe,
        "decoded": True,
        "events": events,
    }
    (output / "workflow.json").write_text(json.dumps(report, indent=2) + "\n")
    print("Passed", attempts, probe)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--chrome", default=shutil.which("google-chrome") or shutil.which("chromium")
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=False, parents=True)
    with TemporaryDirectory() as tmp:
        verify(Path(tmp), args.chrome, args.output.resolve())

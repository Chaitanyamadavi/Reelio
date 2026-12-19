import shutil
import subprocess
from contextlib import contextmanager
from threading import Barrier, Event
from time import monotonic, sleep
from uuid import UUID, uuid4, uuid5

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from reelio_api.main import app
from reelio_api.projects import get_project_store
from reelio_core.errors import EditConflict
from reelio_core.models import ProjectSettings
from reelio_core.store import ProjectStore
from reelio_render.errors import RenderFailed
from reelio_workflow.models import Source, Workflow
from reelio_workflow.scheduler import Capacity, Scheduler

ORIGIN = "http://127.0.0.1"
EDITOR = {"origin": ORIGIN, "sec-fetch-site": "same-origin"}


def source(name="input", **options):
    return {
        "id": name,
        "action": {"kind": "import", "asset_id": str(uuid4())},
        **options,
    }


def definition(*tasks, **options):
    return Workflow(name="Test", request_id=uuid4(), revision=0, tasks=tasks, **options)


@pytest.mark.parametrize(
    "tasks",
    [
        [source(), source()],
        [source(needs=["missing"])],
        [source("one", needs=["two"]), source("two", needs=["one"])],
        [source(), {"id": "cut", "needs": ["input"], "action": {"kind": "edit"}}],
        [{"id": "bad", "action": {"kind": "import", "path": "/tmp/untrusted"}}],
        [{"id": "bad", "action": {"kind": "export"}}],
    ],
)
def test_invalid_graph(tasks):
    with pytest.raises(ValidationError):
        definition(*tasks)


def wait(read, predicate, timeout=8):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        value = read()
        if predicate(value):
            return value
        sleep(0.02)
    pytest.fail(f"Workflow did not settle: {value}")


def output(ctx):
    return Source(
        asset_id=ctx.task.action.asset_id,
        duration_us=1,
        has_audio=False,
        sha256="0" * 64,
    ), False


@contextmanager
def running(tmp_path, execute, capacity=lambda gpu: Capacity(8, 4096, 1024)):
    store = ProjectStore(tmp_path)
    project = store.create("Test", ProjectSettings()).id
    jobs = Scheduler(store, execute, capacity)
    try:
        yield jobs, project
    finally:
        jobs.shutdown()


def test_parallel_join_and_replay(tmp_path):
    rendezvous = Barrier(2, timeout=3)

    def execute(ctx):
        rendezvous.wait()
        return output(ctx)

    with running(tmp_path, execute) as (jobs, project):
        workflow = definition(source("a"), source("b"))
        run = jobs.start(project, workflow)
        assert jobs.start(project, workflow).id == run.id
        with pytest.raises(EditConflict):
            jobs.start(project, workflow.model_copy(update={"name": "Other"}))
        done = wait(
            lambda: jobs.journal.get(project, run.id), lambda r: r.status == "succeeded"
        )
        assert [s.attempts for s in done.tasks.values()] == [1, 1]


def test_sequential_pause_resume_and_cancel(tmp_path):
    entered = Event()
    release = Event()

    def execute(ctx):
        if ctx.task.id == "a":
            entered.set()
            assert release.wait(3)
        else:
            ctx.stop.wait(3)
            ctx.check()
        return output(ctx)

    with running(tmp_path, execute) as (jobs, project):
        run = jobs.start(project, definition(source("a"), source("b"), parallelism=1))

        def read():
            return jobs.journal.get(project, run.id)

        assert entered.wait(2)
        jobs.control(project, run.id, "pause")
        release.set()
        paused = wait(read, lambda r: r.status == "paused")
        assert (
            paused.tasks["a"].status == "succeeded" and paused.tasks["b"].attempts == 0
        )
        jobs.control(project, run.id, "resume")
        wait(read, lambda r: r.tasks["b"].status == "running")
        jobs.control(project, run.id, "cancel")
        final = wait(read, lambda r: r.status == "cancelled")
        assert final.tasks["a"].attempts == 1
        assert final.tasks["b"].status == "cancelled"
        with pytest.raises(EditConflict):
            jobs.control(project, run.id, "resume")


@pytest.mark.parametrize(
    "budget,reason",
    [
        (Capacity(1, 4096, 512), "CPU"),
        (Capacity(4, 128, 512), "RAM"),
        (Capacity(4, 4096, 0), "GPU memory"),
    ],
)
def test_resource_admission(tmp_path, budget, reason):
    free = [budget]
    with running(tmp_path, output, lambda gpu: free[0]) as (jobs, project):
        run = jobs.start(
            project,
            definition(source(resources={"cpu": 2, "ram_mib": 256, "gpu_mib": 300})),
        )

        def read():
            return jobs.journal.get(project, run.id)

        waiting = wait(read, lambda r: reason in r.tasks["input"].message)
        assert waiting.tasks["input"].attempts == 0
        free[0] = Capacity(4, 4096, 512)
        wait(read, lambda r: r.status == "succeeded")


def test_timeout_and_bounded_retries(tmp_path):
    def execute(ctx):
        if ctx.run.tasks["input"].attempts == 1:
            ctx.stop.wait(3)
            ctx.check()
        raise RenderFailed("Temporary failure")

    with running(tmp_path, execute) as (jobs, project):
        run = jobs.start(
            project,
            definition(
                source(timeout_s=0.2, retry={"max_attempts": 2, "backoff_s": 0.1})
            ),
        )
        failed = wait(
            lambda: jobs.journal.get(project, run.id), lambda r: r.status == "failed"
        )
        assert failed.tasks["input"].attempts == 2
        log = jobs.journal.events(project, run.id, 0)
        assert any(e.message == "Task timed out" and e.status == "retry" for e in log)
        assert failed.tasks["input"].message == "Temporary failure"
        jobs.execute = output
        jobs.control(project, run.id, "resume")
        done = wait(
            lambda: jobs.journal.get(project, run.id), lambda r: r.status == "succeeded"
        )
        assert done.tasks["input"].attempts == 3


def test_recover_worker_interruption(tmp_path):
    entered = Event()

    def execute(ctx):
        if ctx.task.id == "b":
            entered.set()
            ctx.stop.wait(3)
            ctx.check()
        return output(ctx)

    with running(tmp_path, execute) as (jobs, project):
        run = jobs.start(project, definition(source("a"), source("b"), parallelism=1))
        assert entered.wait(2)
    resumed = Scheduler(jobs.store, output)
    try:
        assert resumed.journal.get(project, run.id).status == "interrupted"
        resumed.control(project, run.id, "resume")
        final = wait(
            lambda: resumed.journal.get(project, run.id),
            lambda r: r.status == "succeeded",
        )
        assert [s.attempts for s in final.tasks.values()] == [1, 2]
    finally:
        resumed.shutdown()


def test_media_workflow_and_checkpoint_reuse(tmp_path, ffprobe, monkeypatch):
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg is needed for workflow integration.")
    store = ProjectStore(tmp_path / "projects", ffprobe)
    monkeypatch.setitem(app.dependency_overrides, get_project_store, lambda: store)
    source_path = tmp_path / "fixture.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=30:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=duration=2",
            "-threads",
            "1",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            source_path,
        ],
        check=True,
    )
    with TestClient(app, base_url=ORIGIN) as client:
        project = client.post(
            "/api/projects",
            json={
                "name": "Workflow",
                "settings": {"resolution": {"width": 320, "height": 180}},
            },
        ).json()["id"]
        url = f"/api/projects/{project}"
        uploads = url + "/clipping/uploads"
        data = source_path.read_bytes()
        asset = client.post(
            uploads, json={"filename": "input.mp4", "size": len(data)}
        ).json()["id"]
        client.patch(f"{uploads}/{asset}?offset=0", content=data).raise_for_status()
        workflow = definition(
            {"id": "final", "needs": ["preview"], "action": {"kind": "export"}},
            {"id": "preview", "needs": ["cut"], "action": {"kind": "render"}},
            {"id": "cut", "needs": ["pick"], "action": {"kind": "edit"}},
            {
                "id": "pick",
                "needs": ["measure"],
                "action": {"kind": "select", "duration_us": 1000000},
            },
            {"id": "measure", "needs": ["video"], "action": {"kind": "analyze"}},
            {"id": "video", "action": {"kind": "import", "upload_id": asset}},
        ).model_dump(mode="json")
        base = url + "/workflows"
        run = client.post(base, json=workflow).raise_for_status().json()
        path = base + "/" + run["id"]

        def read():
            return client.get(path).raise_for_status().json()

        wait(read, lambda r: r["status"] == "approval")
        assert (
            client.get(f"/api/projects/{uuid4()}/workflows/{run['id']}").status_code
            == 404
        )
        approve = path + "/tasks/cut/approve"
        assert (
            client.post(
                approve, headers={**EDITOR, "x-reelio-client": "mcp"}
            ).status_code
            == 403
        )
        client.post(approve, headers=EDITOR).raise_for_status()
        assert client.post(approve, headers=EDITOR).status_code == 409
        ready = wait(read, lambda r: r["status"] == "approval")
        assert ready["tasks"]["final"]["status"] == "approval"
        assert ready["tasks"]["cut"]["artifact"]["revision"] == 1
        assert client.get(path + "/tasks/preview/video").status_code == 200
        assert client.get(path + "/tasks/final/video").status_code == 404
        assert client.post(base, json=workflow).json()["id"] == run["id"]
        assert client.get(url + "/snapshot").json()["revision"] == 1
        cursor = ready["cursor"]
    with TestClient(app, base_url=ORIGIN) as client:
        assert read()["cursor"] == cursor
        client.post(path + "/tasks/final/approve", headers=EDITOR).raise_for_status()
        done = wait(read, lambda r: r["status"] == "succeeded")
        assert all(t["attempts"] == 1 for t in done["tasks"].values())
        stream = client.get(path + "/stream", headers={"Last-Event-ID": str(cursor)})
        assert (
            f"id: {cursor + 1}\n" in stream.text
            and f"id: {cursor}\n" not in stream.text
        )
        assert "event: idle" in stream.text
        retry = {
            **workflow,
            "revision": 1,
            "request_id": str(uuid4()),
            "tasks": workflow["tasks"][3:],
        }
        cached = client.post(base, json=retry).json()["id"]
        result = wait(
            lambda: client.get(base + "/" + cached).json(),
            lambda r: r["status"] == "succeeded",
        )
        assert all(result["tasks"][key]["cached"] for key in ("measure", "pick"))
        assert len(client.get(url).json()["assets"]) == 1
        assert (
            client.get(
                path + "/tasks/final/video", headers={"Range": "bytes=0-20"}
            ).status_code
            == 206
        )
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get(path + "/tasks/final/video").content[4:8] == b"ftyp"
        assert read()["status"] == "succeeded"
        assert (
            store.planned_edit_revision(
                store.list_projects()[0].id, uuid5(UUID(run["id"]), "cut")
            )
            == 1
        )

        # Reuse the preview after restart without repeating the edit. A source
        # replacement after review must never reach the final encoder.
        reuse = {
            **retry,
            "request_id": str(uuid4()),
            "tasks": [
                {"id": "preview", "action": {"kind": "render"}},
                workflow["tasks"][0],
            ],
        }
        second = client.post(base, json=reuse).raise_for_status().json()["id"]
        second_path = base + "/" + second

        def again():
            return client.get(second_path).raise_for_status().json()

        waiting = wait(again, lambda r: r["status"] == "approval")
        assert waiting["tasks"]["preview"]["cached"]
        assert (
            waiting["tasks"]["preview"]["artifact"]
            == ready["tasks"]["preview"]["artifact"]
        )
        media = store.media_path(UUID(project), UUID(asset))
        media.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        client.post(
            second_path + "/tasks/final/approve", headers=EDITOR
        ).raise_for_status()
        rejected = wait(again, lambda r: r["status"] == "failed")
        assert "preview inputs changed" in rejected["tasks"]["final"]["message"]
        assert rejected["tasks"]["final"]["attempts"] == 1


def test_edit_receipt_survives_lost_checkpoint_and_stale_revision(
    tmp_path, monkeypatch
):
    from reelio_workflow.executors import Engines

    store = ProjectStore(tmp_path)
    project = store.create("Titles", ProjectSettings()).id
    jobs = Scheduler(store, Engines(store, None, None, None))
    body = {
        "name": "Titles",
        "request_id": str(uuid4()),
        "revision": 0,
        "tasks": [
            {
                "id": "title",
                "retry": {"backoff_s": 0},
                "action": {
                    "kind": "edit",
                    "treatment": {
                        "operations": [
                            {
                                "kind": "text",
                                "element": {
                                    "text": "Opening",
                                    "start_us": 0,
                                    "end_us": 1_000_000,
                                },
                            }
                        ]
                    },
                },
            }
        ],
    }
    commit = store.apply_planned_edit
    commits = []

    def lost(*args):
        commits.append(commit(*args))
        raise RenderFailed("Stopped after the project commit")

    monkeypatch.setattr(store, "apply_planned_edit", lost)

    def until(run, status):
        return wait(
            lambda: jobs.journal.get(project, run.id), lambda r: r.status == status
        )

    try:
        run = jobs.start(project, Workflow.model_validate(body))
        stale = jobs.start(
            project, Workflow.model_validate({**body, "request_id": str(uuid4())})
        )
        until(run, "approval")
        jobs.control(project, run.id, "approve", "title")
        result = until(run, "succeeded")
        assert result.tasks["title"].attempts == 2
        assert result.tasks["title"].artifact.revision == 1
        assert jobs.start(project, Workflow.model_validate(body)).id == run.id
        until(stale, "approval")
        jobs.control(project, stale.id, "approve", "title")
        failed = until(stale, "failed")
        assert failed.tasks["title"].attempts == 1
        assert commits == [1]
        assert len(store.load(project).timeline.text) == 1
    finally:
        jobs.shutdown()


def test_timeout_when_executor_returns_after_deadline(tmp_path):
    def slow(ctx):
        sleep(0.03)
        return output(ctx)

    with running(tmp_path, slow) as (jobs, project):
        run = jobs.start(
            project, definition(source(timeout_s=0.01, retry={"max_attempts": 1}))
        )
        failed = wait(
            lambda: jobs.journal.get(project, run.id), lambda r: r.status == "failed"
        )
        assert failed.tasks["input"].message == "Task timed out"

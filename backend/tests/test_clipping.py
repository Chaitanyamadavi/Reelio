import json
import subprocess
from datetime import UTC, datetime
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from reelio_api.main import app
from reelio_api.projects import get_project_store
from reelio_clipping.analysis import AnalysisJobs, assets_for
from reelio_clipping.batches import BatchExports
from reelio_clipping.candidates import generate_candidates, mutate
from reelio_clipping.models import (
    AnalysisRequest,
    BatchRequest,
    BoundaryEdit,
    CandidateRequest,
    ExportItem,
    NewCandidate,
    Output,
    Produce,
    RankItem,
    RankRequest,
    Recommendation,
    Signal,
    Style,
)
from reelio_clipping.production import produce
from reelio_clipping.repository import Repository
from reelio_core.errors import EditConflict, InvalidEdit
from reelio_core.models import Project, ProjectSettings
from reelio_core.store import ProjectStore
from reelio_render.jobs import ExportJobs, ExportStatus


def wait(load, timeout=20):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        result = load()
        if result is not None:
            return result
        sleep(0.03)
    pytest.fail("Timed out waiting for clipping work")


@pytest.fixture
def clipping(tmp_path, ffprobe):
    source = tmp_path / "recordings"
    source.mkdir()
    media = source / "episode.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=10:d=18",
            "-f",
            "lavfi",
            "-i",
            "sine=440:sample_rate=16000:d=18",
            "-c:v",
            "libx264",
            "-threads",
            "1",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            str(media),
        ],
        check=True,
        timeout=20,
    )
    store = ProjectStore(tmp_path / "projects", ffprobe)
    project = store.create("Clipping fixture", ProjectSettings())
    (asset,) = store.import_generated(project.id, [media], lambda: None)
    return store, project, asset


def analyze(store, project, asset, jobs, *, speech="provided"):
    repo = Repository(store, project.id)
    request = AnalysisRequest(asset_ids=(asset.id,), speech=speech, content="education")
    job = jobs.start(store, project.id, request)

    def terminal():
        status = jobs.status(repo, job.id)
        return status if status.status in {"succeeded", "failed", "cancelled"} else None

    result = wait(terminal)
    assert result.status == "succeeded", result.error
    return repo, result


def test_resumable_upload_and_user_inputs(clipping, tmp_path, monkeypatch, wav_bytes):
    store, project, asset = clipping
    monkeypatch.setitem(app.dependency_overrides, get_project_store, lambda: store)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        root = f"/api/projects/{project.id}/clipping"
        created = client.post(
            root + "/uploads",
            json={"filename": "long audio.wav", "size": len(wav_bytes)},
        )
        assert created.status_code == 201, created.text
        key = created.json()["id"]
        assert (
            client.patch(
                root + f"/uploads/{key}?offset=0", content=wav_bytes[:1000]
            ).json()["offset"]
            == 1000
        )
        assert (
            client.patch(
                root + f"/uploads/{key}?offset=0", content=wav_bytes[:1000]
            ).status_code
            == 409
        )
        assert client.get(root + f"/uploads/{key}").json()["offset"] == 1000
        assert client.post(root + f"/uploads/{key}/complete").status_code == 409
        assert (
            client.patch(
                root + f"/uploads/{key}?offset=1000", content=wav_bytes[1000:]
            ).status_code
            == 200
        )
        imported = client.post(root + f"/uploads/{key}/complete")
        assert imported.status_code == 200, imported.text
        assert imported.json()["asset"]["id"] == key
        assert client.post(root + f"/uploads/{key}/complete").json() == imported.json()
        assert (
            client.put(
                root + "/inputs/transcript",
                json={
                    "asset_id": str(asset.id),
                    "cues": [
                        {
                            "text": "Why start here?",
                            "start_us": 1_000_000,
                            "end_us": 3_000_000,
                        },
                        {
                            "text": "Because the workflow is simple.",
                            "start_us": 3_200_000,
                            "end_us": 8_500_000,
                        },
                    ],
                },
            ).status_code
            == 200
        )
        assert (
            client.put(
                root + "/inputs/chat",
                json={
                    "asset_id": str(asset.id),
                    "events": [{"time_us": 6_000_000, "count": 15}],
                },
            ).status_code
            == 200
        )
        status = client.post(
            root + "/analyses",
            json={"asset_ids": [str(asset.id)], "speech": "provided"},
        )
        assert status.status_code == 202, status.text
        run = status.json()["id"]

        def completed():
            item = client.get(root + f"/analyses/{run}").json()
            return item if item["status"] in {"succeeded", "failed"} else None

        assert wait(completed)["status"] == "succeeded"
        excerpt = client.get(
            root + f"/analyses/{run}/transcript", params={"q": "workflow", "limit": 1}
        ).json()
        assert excerpt["items"][0]["answer_likely"]
        summary = client.get(root + f"/analyses/{run}/summary").json()[0]
        assert summary["audio_activity_us"] > 5_000_000
        generated = client.post(
            root + f"/analyses/{run}/candidates/generate",
            json={"revision": 0, "duration_us": 8_000_000, "topics": ["workflow"]},
        )
        assert generated.status_code == 200, generated.text
        assert generated.json()["items"][0]["components"]["topic"] > 0
        assert generated.json()["items"][0]["components"]["chat"] > 0


def test_checkpoint_cancel_and_resume(clipping, monkeypatch, tmp_path):
    store, project, asset = clipping
    import reelio_clipping.analysis as implementation

    monkeypatch.setattr(implementation, "CHUNK_US", 6_000_000)
    reached = Event()
    continue_ = Event()
    attempts = []

    def signal(_ffmpeg, _asset, _path, _work, start, end, _mode, _detector):
        attempts.append(start)
        if start == 6_000_000:
            reached.set()
            assert continue_.wait(10)
        return [Signal(start_us=start, end_us=end, audio=0.5, activity=1)], []

    monkeypatch.setattr(implementation, "_signals", signal)
    original = AnalysisJobs("ffmpeg", tmp_path)
    repo = Repository(store, project.id)
    request = AnalysisRequest(asset_ids=(asset.id,), speech="none")
    job = original.start(store, project.id, request)
    assert reached.wait(10)
    assert original.status(repo, job.id).completed_chunks == 1
    original.cancel(repo, job.id)
    continue_.set()
    original.shutdown()
    assert original.status(repo, job.id).status == "cancelled"
    new = AnalysisJobs("ffmpeg", tmp_path)
    repo.update(job.id, status="running")
    assert new.status(repo, job.id).status == "interrupted"
    new.start(store, project.id, request, resume=job.id)

    def completed():
        status = new.status(repo, job.id)
        return status if status.status == "succeeded" else None

    result = wait(completed)
    assert result.reused_chunks == 1 and result.completed_chunks == 3
    assert attempts.count(0) == 1
    assert attempts.count(6_000_000) == 1
    new.shutdown()


def test_candidate_revision_agent_ranks_and_non_destructive_short(clipping, tmp_path):
    store, project, asset = clipping
    from reelio_clipping.analysis import store_input
    from reelio_clipping.models import TranscriptInput
    from reelio_core.models import TimedText

    base = Repository(store, project.id)
    store_input(
        base,
        asset,
        TranscriptInput(
            asset_id=asset.id,
            cues=(
                TimedText(
                    text="How do we build useful clips?",
                    start_us=1_000_000,
                    end_us=4_000_000,
                ),
                TimedText(
                    text="Because a complete idea deserves context.",
                    start_us=4_200_000,
                    end_us=8_000_000,
                ),
                TimedText(
                    text="Here is the compact plan.",
                    start_us=11_000_000,
                    end_us=15_500_000,
                ),
            ),
        ),
    )
    jobs = AnalysisJobs("ffmpeg", tmp_path)
    repo, run = analyze(store, project, asset, jobs)
    assets = assets_for(store, project.id, repo.request(run.id))
    page = generate_candidates(
        repo,
        run.id,
        assets,
        CandidateRequest(revision=0, duration_us=7_000_000, limit=7),
    )
    assert page.items
    candidate = page.items[0]
    assert all(
        0 <= item.start_us < item.end_us <= asset.duration_us for item in page.items
    )
    with pytest.raises(EditConflict):
        mutate(
            repo,
            run.id,
            assets,
            BoundaryEdit(revision=0, start_us=0, end_us=8_000_000),
            candidate.id,
        )
    with pytest.raises(InvalidEdit):
        mutate(
            repo,
            run.id,
            assets,
            NewCandidate(
                revision=1, asset_id=asset.id, start_us=5_000_000, end_us=90_000_000
            ),
        )
    reviewed = mutate(
        repo,
        run.id,
        assets,
        RankRequest(
            revision=1,
            recommendations=(
                RankItem(
                    id=candidate.id,
                    recommendation=Recommendation(
                        title="A useful clip", hook="Tell a complete story", rank=1
                    ),
                ),
            ),
        ),
    )
    assert reviewed.items[0].score == candidate.score
    request = Produce(
        revision=2,
        candidate_ids=(candidate.id,),
        output=Output(width=360, fps=24),
        style=Style(
            name="Verification", closing=True, background_blur=True, grade="natural"
        ),
    )
    result = produce(store, repo, run.id, request)
    assert not result.items[0].error, result.items[0].error
    child = result.items[0].short
    path, shared = (
        store.media_path(project.id, asset.id),
        store.media_path(child.project_id, asset.id),
    )
    assert path.stat().st_ino == shared.stat().st_ino
    timeline = store.load(child.project_id).timeline
    assert all(
        (
            timeline.tracks,
            timeline.text,
            timeline.motion,
            timeline.audio,
            timeline.camera,
            timeline.visual,
            timeline.scenes,
        )
    )
    assert child == produce(store, repo, run.id, request).items[0].short
    assert (
        store.edit_timeline(child.project_id, 1, "undo").timeline
        == Project.model_validate(
            {
                "name": "Empty",
                "created_at": datetime.now(UTC),
                "updated_at": datetime.now(UTC),
            }
        ).timeline
    )
    assert store.edit_timeline(child.project_id, 2, "redo").timeline == timeline
    jobs.shutdown()


def test_batch_failure_retry_and_durable_output(clipping, monkeypatch):
    store, project, asset = clipping
    repo = Repository(store, project.id)
    ids = [store.create(f"Derived {index}", ProjectSettings()).id for index in range(3)]
    with repo.connect(write=True) as db:
        db.executemany(
            "INSERT INTO shorts VALUES (?,?)",
            [(str(key), '{"output": {}}') for key in ids],
        )
    jobs = ExportJobs()
    started = []
    statuses = {}

    def export(_store, child, revision, **options):
        identifier = uuid4()
        success = child != ids[1] or started.count(child) > 0
        started.append(child)
        folder = store.exports_directory(child)
        folder.mkdir(exist_ok=True)
        if success:
            (folder / f"{identifier}.mp4").write_bytes(b"synthetic output")
        job = ExportStatus(
            id=identifier,
            project_id=child,
            revision=revision,
            status="succeeded" if success else "failed",
            progress=100 if success else 0,
        )
        statuses[identifier] = job
        return job

    monkeypatch.setattr(jobs, "start", export)
    monkeypatch.setattr(jobs, "get", lambda _, identifier: statuses[identifier])
    worker = BatchExports()
    request = BatchRequest(
        items=tuple(ExportItem(project_id=key, revision=0) for key in ids)
    )
    started_batch = worker.start(store, repo, jobs, request)

    def complete():
        reviewed = worker.get(store, repo, started_batch.id)
        return (
            reviewed
            if all(
                item.status in {"succeeded", "failed", "cancelled"}
                for item in reviewed.items
            )
            else None
        )

    first = wait(complete)
    assert tuple(item.status for item in first.items) == (
        "succeeded",
        "failed",
        "succeeded",
    )
    worker.retry(store, repo, jobs, first.id, ids[1])
    final = wait(complete)
    assert all(item.status == "succeeded" for item in final.items)
    assert started.count(ids[0]) == started.count(ids[2]) == 1
    worker.shutdown()
    restarted = BatchExports()
    assert restarted.video(store, repo, final.id, ids[1])[0].is_file()


def test_audio_only_short_and_mixed_clock_regression(tmp_path, clipping):
    from reelio_clipping.models import Candidate
    from reelio_clipping.production import build_short
    from reelio_core.models import FrameRate, Resolution
    from reelio_render.ffmpeg import build_plan, render_mp4

    store, project, asset = clipping
    portrait = ProjectSettings(
        resolution=Resolution(width=180, height=320),
        frame_rate=FrameRate(numerator=30, denominator=1),
    )
    parent = store.load(project.id).model_copy(update={"settings": portrait})
    candidate = Candidate(
        asset_id=asset.id,
        start_us=1_343_000,
        end_us=12_370_000,
        score=0.7,
        components={},
        explanations=(),
    )
    planned = build_short(
        parent,
        asset,
        candidate,
        (),
        (),
        (),
        Produce(revision=0),
        Style(name="Clock regression", motion_intensity=0, captions=None),
        False,
    )
    output = tmp_path / "clock.mp4"
    render_mp4(
        build_plan(parent.model_copy(update={"timeline": planned})),
        lambda source: store.media_path(project.id, source),
        output,
    )
    meta = json.loads(
        subprocess.check_output(
            [store.ffprobe, "-v", "error", "-show_streams", "-of", "json", output]
        )
    )
    picture, audio = meta["streams"]
    assert abs(float(picture["duration"]) - float(audio["duration"])) <= 0.02
    wav = tmp_path / "audio-only.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=6", str(wav)],
        check=True,
        timeout=10,
    )
    (voice,) = store.import_generated(project.id, [wav], lambda: None)
    parent = store.load(project.id).model_copy(update={"settings": portrait})
    audio_candidate = candidate.model_copy(
        update={
            "asset_id": voice.id,
            "start_us": 0,
            "end_us": 5_000_000,
            "excerpt": "What makes the first example work in practice and how should the team try it tomorrow?",
        }
    )
    audio_timeline = build_short(
        parent,
        voice,
        audio_candidate,
        (),
        (),
        (),
        Produce(revision=0),
        Style(name="Audio artwork", captions=None),
        False,
    )
    title = audio_timeline.scenes[0].layers[0]
    assert title.font_size == 30 and len(title.text) <= 72 and title.text.endswith("…")
    assert not audio_timeline.tracks and len(audio_timeline.scenes) == 1
    assert audio_timeline.audio.tracks[0].clips[0].asset_id == voice.id


def test_batch_can_cancel_queued_item_without_losing_other_outputs(
    clipping, monkeypatch
):
    store, project, _ = clipping
    repo = Repository(store, project.id)
    children = [
        store.create(f"Short {number}", ProjectSettings()).id for number in (1, 2)
    ]
    with repo.connect(write=True) as db:
        db.executemany(
            "INSERT INTO shorts VALUES (?,?)",
            [(str(child), '{"output": {}}') for child in children],
        )
    exports = ExportJobs()
    fake_job = uuid4()
    blocked = Event()
    finish = Event()

    def start(_store, child, revision, **opts):
        assert child == children[0]
        return ExportStatus(
            id=fake_job, project_id=child, revision=revision, status="running"
        )

    def get(child, _job):
        blocked.set()
        return ExportStatus(
            id=fake_job,
            project_id=child,
            revision=0,
            status="succeeded" if finish.is_set() else "running",
        )

    monkeypatch.setattr(exports, "start", start)
    monkeypatch.setattr(exports, "get", get)
    worker = BatchExports()
    batch = worker.start(
        store,
        repo,
        exports,
        BatchRequest(
            items=tuple(ExportItem(project_id=child, revision=0) for child in children)
        ),
    )
    assert blocked.wait(5)
    current = worker.cancel(repo, exports, batch.id, children[1])
    assert current.items[1].status == "cancelled"
    finish.set()

    def complete():
        current = worker.get(store, repo, batch.id)
        return current if current.items[0].status == "succeeded" else None

    assert wait(complete).items[1].status == "cancelled"
    worker.shutdown()


def test_picture_sampling_detects_abrupt_change(clipping, tmp_path):
    from reelio_clipping.analysis import _picture

    store, project, _ = clipping
    source = tmp_path / "abrupt.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=160x90:r=12:d=2",
            "-f",
            "lavfi",
            "-i",
            "color=white:s=160x90:r=12:d=2",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0[out]",
            "-map",
            "[out]",
            "-c:v",
            "libx264",
            "-threads",
            "1",
            str(source),
        ],
        check=True,
        timeout=15,
    )
    (asset,) = store.import_generated(project.id, [source], lambda: None)
    work = tmp_path / "sample"
    work.mkdir()
    picture = _picture(
        "ffmpeg",
        asset,
        store.media_path(project.id, asset.id),
        work,
        0,
        4_000_000,
        "eco",
        None,
    )
    assert picture[2_000_000][:2] == (1.0, 1)
    assert sum(cuts for _, cuts, _ in picture.values()) == 1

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
    assert sum(sample[1] for sample in picture.values()) == 1


def test_highlights_require_sustained_activity_across_the_source():
    from reelio_clipping.candidates import Source, deduplicate
    from reelio_clipping.highlights import distinct_picks, highlight_candidates
    from reelio_core.models import MediaAsset

    second = 1_000_000
    asset = MediaAsset(
        filename="run.mp4", kind="video", has_audio=True, duration_us=300 * second
    )
    settings = CandidateRequest(revision=0, duration_us=22 * second)
    source = Source(asset, regions=[(0, asset.duration_us)])
    for t in range(300):
        flash = 10 <= t <= 11
        source.signals.append(
            Signal(
                start_us=t * second,
                end_us=(t + 1) * second,
                visual=float(flash),
                cuts=int(flash),
                activity=float(flash),
                audio=float(flash),
                peaks=5 if flash else 0,
            )
        )
    source.__post_init__()
    job = uuid4()

    def picks():
        return distinct_picks(
            deduplicate(highlight_candidates(source, settings, None, job), 40)
        )

    assert not picks()
    # The strongest event spans an analysis chunk boundary, late in the file.
    for t in [*range(30, 36), *range(232, 247)]:
        source.signals[t] = source.signals[t].model_copy(
            update={
                "visual": 0.12 if t < 100 else 0.16 + (t - 232) * 0.02,
                "activity": 0.7,
                "audio": 0.5,
            }
        )
    best, other = picks()
    assert best.start_us < 232 * second and best.end_us > 247 * second
    source.signals[232] = source.signals[232].model_copy(update={"cuts": 1})
    assert picks()[0].start_us < 232 * second
    assert "Motion" in best.explanations[0] and "audio" in best.explanations[0]
    assert 12 * second < other.start_us < 30 * second < other.end_us < best.start_us


def test_highlights_dialogue_keeps_answers_and_rejects_repeats():
    from reelio_clipping.analysis import structure
    from reelio_clipping.candidates import Source, deduplicate
    from reelio_clipping.highlights import distinct_picks, highlight_candidates
    from reelio_core.models import MediaAsset, TimedText

    asset = MediaAsset(filename="talk.mp4", kind="video", duration_us=60_000_000)
    cues = [
        TimedText(
            text=text,
            start_us=(offset + start) * 1_000_000,
            end_us=(offset + end) * 1_000_000,
        )
        for offset in (0, 25)
        for start, end, text in [
            (2, 5, "Why do we need a buffer?"),
            (5, 12, "Because a little space gives us time to finish the thought."),
            (13, 20, "How can we make a better plan for tomorrow?"),
            (20, 24, "We can write it today."),
        ]
    ]
    source = Source(
        asset, cues=list(structure(asset.id, cues)), regions=[(0, asset.duration_us)]
    )
    pool = deduplicate(
        highlight_candidates(source, CandidateRequest(revision=0), None, uuid4()), 40
    )
    picks = distinct_picks(pool)
    assert len(pool) > len(picks) == 2
    assert all("?" in item.excerpt and item.excerpt.endswith(".") for item in picks)
    assert all(item.excerpt.count("?") == 1 for item in picks)
    assert picks[0].end_us <= picks[1].start_us or picks[1].end_us <= picks[0].start_us


def test_voice_upgrade_refreshes_samples_but_reuses_timed_speech(
    clipping, tmp_path, monkeypatch
):
    from reelio_clipping.analysis import SpeechWorker
    from reelio_clipping.candidates import source_data
    from reelio_core.models import TimedText

    store, project, asset = clipping
    jobs = AnalysisJobs("ffmpeg", tmp_path)
    calls = []
    cue = TimedText(text="Why save the transcript?", start_us=0, end_us=3_000_000)

    def transcribe(*args):
        calls.append(1)
        return (cue,)

    monkeypatch.setattr(SpeechWorker, "transcribe", transcribe)
    repo, old = analyze(store, project, asset, jobs, speech="local")
    repo.update(old.id, voice_version=0)
    current = jobs.start(
        store,
        project.id,
        AnalysisRequest(asset_ids=(asset.id,), speech="auto"),
        reuse_samples=True,
    )
    assert current.reused_chunks == 0 and current.reused_transcript
    wait(lambda: jobs.status(repo, current.id).status == "succeeded")
    assert calls == [1]
    assert source_data(repo, current.id, asset).cues[0].cue == cue


def test_highlights_fallback_reuse_and_transcript_change(
    clipping, tmp_path, monkeypatch
):
    from reelio_api import clipping as api
    from reelio_clipping.analysis import SpeechWorker
    from reelio_render.errors import RenderFailed

    store, project, asset = clipping
    monkeypatch.setitem(app.dependency_overrides, get_project_store, lambda: store)
    monkeypatch.setattr(api, "analyses", AnalysisJobs("ffmpeg", tmp_path))
    monkeypatch.setattr(api, "find_spec", lambda name: True)
    weights = tmp_path / "models--Systran--faster-whisper-tiny/snapshots/test/model.bin"
    weights.parent.mkdir(parents=True)
    weights.touch()
    calls = []

    def unavailable(self, *args):
        calls.append(self.options.allow_download)
        raise RenderFailed("Missing local model")

    monkeypatch.setattr(SpeechWorker, "transcribe", unavailable)
    root = f"/api/projects/{project.id}/clipping"
    with TestClient(app, base_url="http://127.0.0.1") as client:

        def run():
            response = client.post(
                root + "/highlights/analysis", json={"asset_id": str(asset.id)}
            )
            assert response.status_code == 202, response.text
            path = root + "/analyses/" + response.json()["id"]

            def completed():
                job = client.get(path).json()
                return job if job["status"] not in {"running", "queued"} else None

            job = wait(completed)
            assert job["status"] == "succeeded"
            result = client.post(
                path + "/highlights", json={"revision": job["candidate_revision"]}
            )
            assert result.status_code == 200, result.text
            return job, result.json(), path

        job, picks, path = run()
        assert job["speech_unavailable"] and calls == [False]
        assert picks["items"] and not picks["items"][0]["excerpt"]
        assert (
            client.post(path + "/highlights", json={"revision": 0}).status_code == 409
        )
        assert run()[0]["id"] == job["id"]
        assert calls == [False]
        response = client.put(
            root + "/inputs/transcript",
            json={
                "asset_id": str(asset.id),
                "cues": [
                    {
                        "text": "Why save a draft?",
                        "start_us": 1_000_000,
                        "end_us": 4_000_000,
                    },
                    {
                        "text": "Because it keeps your work editable.",
                        "start_us": 4_000_000,
                        "end_us": 12_000_000,
                    },
                ],
            },
        )
        assert response.status_code == 200
        updated, picks, path = run()
        assert updated["id"] != job["id"] and updated["reused_chunks"] == 1
        assert calls == [False] and "editable" in picks["items"][0]["excerpt"]
        candidate = picks["items"][0]
        result = client.post(
            path + "/shorts",
            json={
                "candidate_ids": [candidate["id"]],
                "revision": picks["revision"],
                "style": {"name": "Shorts", "cut": "off", "captions": "minimal"},
            },
        ).json()
        child = client.get(
            "/api/projects/" + result["items"][0]["short"]["project_id"]
        ).json()
        assert (
            child["timeline"]["text"]
            and child["timeline"]["output_aspect_ratio"] == "9:16"
        )
        assert (
            child["timeline"]["tracks"][0]["clips"][0]["source_start_us"]
            == candidate["start_us"]
        )

        created = result["items"][0]["short"]
        assert created["duration_us"] >= 15_000_000
        too_short = client.put(
            root + "/shorts/" + created["project_id"] + "/edit",
            json={
                "revision": created["revision"],
                "start_us": created["start_us"],
                "end_us": created["start_us"] + 14_999_999,
            },
        )
        assert too_short.status_code == 422 and "15 seconds" in too_short.text
        # Simulate a generated project saved before layouts were introduced.
        old = result["items"][0]["short"]
        old.pop("layouts")
        child_id = old["project_id"]
        with Repository(store, project.id).connect(write=True) as db:
            db.execute(
                "UPDATE shorts SET data=? WHERE id=?", (json.dumps(old), child_id)
            )
        assert client.get(root + "/shorts").json()["items"][0]["layouts"] == {}
        draft = root + "/shorts/" + child_id
        revision = {"revision": old["revision"]}
        assert client.put(
            draft + "/layouts/horizontal",
            json={**revision, "layout": {"framing": "fill", "x": 0.2}},
        ).is_success
        assert client.put(
            draft + "/layouts/vertical",
            json={**revision, "layout": {"framing": "fit", "caption_y": 65}},
        ).is_success
        layouts = client.get(root + "/shorts").json()["items"][0]["layouts"]
        assert (
            layouts["horizontal"]["x"] == 0.2 and layouts["vertical"]["caption_y"] == 65
        )
        assert client.get("/api/projects/" + child_id).json() == child
        assert (
            client.put(
                draft + "/layouts/vertical", json={"revision": 999, "layout": {}}
            ).status_code
            == 409
        )
        assert (
            client.put(
                draft + "/layouts/vertical", json={**revision, "layout": {"x": 1.5}}
            ).status_code
            == 422
        )


def test_automatic_speech_suppresses_isolated_guesses_but_keeps_short_replies():
    from reelio_clipping.analysis import supported_speech
    from reelio_core.models import TimedText

    cues = (
        TimedText(text="You", start_us=0, end_us=1_200_000),
        TimedText(text="Is this the full clip?", start_us=9_000_000, end_us=11_000_000),
        TimedText(text="Yes.", start_us=11_300_000, end_us=11_900_000),
    )
    assert tuple(supported_speech(cues)) == cues[1:]


def test_five_minute_highlights(tmp_path, ffprobe):
    """Five held reveals, three timed hooks, a shout and a percussive decay."""
    import numpy as np

    from reelio_clipping.analysis import store_input
    from reelio_clipping.candidates import save_ranked, source_data
    from reelio_clipping.highlights import rank_shorts
    from reelio_clipping.models import TranscriptInput
    from reelio_core.models import TimedText
    from reelio_render.ffmpeg import build_plan

    second = 1_000_000
    rate = 8000
    t = np.arange(rate) / rate
    pcm = np.zeros((300, rate))
    # Vary the harmonic envelope. Two quiet reference lines and a raised voice.
    for at, pitch, gain in ((140, 150, 0.04), (144, 150, 0.04), (150, 230, 0.32)):
        phase = 2 * np.pi * (pitch * t + 0.6 * np.sin(6 * np.pi * t))
        pcm[at] = gain * (
            np.sin(phase)
            + (0.55 + 0.42 * np.sin(10 * np.pi * t)) * np.sin(phase * 2)
            + 0.48 * np.sin(phase * 4)
            + 0.28 * np.sin(phase * 7)
        )
    pcm[240] = np.random.default_rng(4).uniform(-1, 1, rate) * np.exp(-4 * t)
    pcm[264:276] = 0.95 * np.sin(2 * np.pi * 330 * t)
    audio = tmp_path / "events.pcm"
    (pcm * 30000).astype("<i2").tofile(audio)
    reveals = (1, 60, 120, 180, 298)
    boxes = ",".join(
        f"drawbox=x={10 + i * 13}:y=15:w=65:h=54:c=white:t=fill:enable='between(t,{at},{at + 4})'"
        for i, at in enumerate(reveals)
    )
    path = tmp_path / "mixed.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=black:s=160x90:r=8:d=300,{boxes}",
            "-f",
            "s16le",
            "-ar",
            str(rate),
            "-i",
            audio,
            "-c:v",
            "libx264",
            "-threads",
            "1",
            "-preset",
            "ultrafast",
            "-c:a",
            "pcm_s16le",
            path,
        ],
        check=True,
    )
    store = ProjectStore(tmp_path / "projects", ffprobe)
    project = store.create("Five minutes", ProjectSettings())
    (asset,) = store.import_generated(project.id, [path], lambda: None)
    hooks = {
        30: ("Why did the door open?", "The cat finally found the switch."),
        90: ("What happened to our ticket?", "It turns out the driver had it."),
        210: ("How do you land on Mars?", "You need a rocket and a parachute."),
    }
    cues = tuple(
        TimedText(
            text=text, start_us=(at - 4 + i * 4) * second, end_us=(at + i * 4) * second
        )
        for at, pair in hooks.items()
        for i, text in enumerate(pair)
    )
    store_input(
        Repository(store, project.id),
        asset,
        TranscriptInput(asset_id=asset.id, cues=cues),
    )
    jobs = AnalysisJobs("ffmpeg", tmp_path)
    repo, job = analyze(store, project, asset, jobs)
    jobs.shutdown()
    source = source_data(repo, job.id, asset)
    request = CandidateRequest(revision=0, limit=40)
    picks, pool, reason = rank_shorts(source, request, job.id, "auto", 10)
    for mode in ("visual_first", "dialogue"):
        prioritized, _, shortfall = rank_shorts(source, request, job.id, mode, 10)
        assert len(prioritized) == 10 and shortfall is None
        assert ("thought" if mode == "dialogue" else "payoff") in prioritized[
            0
        ].components
    assert len(picks) == 10 and reason is None, [
        (c.moment_us, c.explanations[0]) for c in picks
    ]
    for at in (*reveals, *hooks, 150, 240):
        (match,) = [c for c in picks if c.start_us <= at * second < c.end_us]
        if at in hooks:
            assert hooks[at][1] in match.excerpt
        if at == 150:
            assert match.components["voice_impact"] > 0.5
    assert all(c.end_us - c.start_us >= 15 * second for c in pool)
    assert picks[0].start_us >= 0 and max(c.end_us for c in picks) == asset.duration_us
    with repo.connect() as db:
        revision = repo.check_revision(job.id, 0, db)

    saved = save_ranked(repo, job.id, request, revision, pool)
    drafts = produce(
        store,
        repo,
        job.id,
        Produce(
            revision=saved.revision,
            candidate_ids=tuple(c.id for c in picks),
            style=Style(name="Test", cut="pauses"),
            output=Output(width=180),
        ),
    )
    assert len(drafts.items) == 10
    assert len({d.short.project_id for d in drafts.items if d.short}) == 10
    for item in drafts.items:
        draft = item.short
        assert draft.duration_us >= 15 * second
        plan = build_plan(store.export_snapshot(draft.project_id, draft.revision))
        assert sum(s.frames for s in plan.segments if s.asset) >= 15 * plan.rate

    def top_visual(recording):
        visual, _, _ = rank_shorts(recording, request, job.id, "visual_first")
        assert not any(c.start_us <= 270 * second < c.end_us for c in visual)
        return visual[0]

    best = top_visual(source)
    assert any(best.start_us <= at * second < best.end_us for at in reveals)
    # Mix a loud unrelated soundtrack without re-encoding the picture.
    noisy = tmp_path / "soundtrack.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            store.media_path(project.id, asset.id),
            "-af",
            "aeval=0.15*val(0)+0.8*sin(2*PI*440*t)",
            "-c:v",
            "copy",
            "-c:a",
            "pcm_s16le",
            noisy,
        ],
        check=True,
    )
    (variant,) = store.import_generated(project.id, [noisy], lambda: None)
    jobs = AnalysisJobs("ffmpeg", tmp_path)
    _, noisy_job = analyze(store, project, variant, jobs, speech="none")
    jobs.shutdown()
    alternate = top_visual(source_data(repo, noisy_job.id, variant))
    assert alternate.moment_us == best.moment_us

    # Exercise the real encoder on the late reveal. Count decoded video frames,
    # since the container can run longer than the picture when it has audio.
    last = max((item.short for item in drafts.items), key=lambda d: d.end_us or 0)
    assert last.end_us == asset.duration_us
    renders = ExportJobs()
    try:
        for preview in (True, False):
            submitted = renders.start(
                store,
                last.project_id,
                last.revision,
                preview=preview,
                minimum_us=last.minimum_us,
            )

            def finished():
                state = renders.get(last.project_id, submitted.id)
                return state if state.status not in {"queued", "running"} else None

            state = wait(finished, timeout=60)
            assert state.status == "succeeded", state.error
            video = renders.output(store, last.project_id, state.id)
            frames = int(
                subprocess.check_output(
                    [
                        ffprobe,
                        "-v",
                        "error",
                        "-count_frames",
                        "-select_streams",
                        "v:0",
                        "-show_entries",
                        "stream=nb_read_frames",
                        "-of",
                        "csv=p=0",
                        video,
                    ]
                )
            )
            assert frames >= 450 and frames == round(last.duration_us * 30 / second)
    finally:
        renders.shutdown()


def test_short_caption_approval_and_persistent_rejection(clipping, monkeypatch):
    from reelio_core.models import TimedText
    from reelio_intelligence import engine

    store, project, asset = clipping
    monkeypatch.setitem(app.dependency_overrides, get_project_store, lambda: store)
    root = f"/api/projects/{project.id}/clipping"
    calls = []

    def speech(worker, wav, length, asset_id):
        calls.append(length)
        return (TimedText(start_us=0, end_us=2_000_000, text="Opening line."),)

    monkeypatch.setattr(engine.SpeechWorker, "transcribe", speech)
    origin = "http://127.0.0.1"
    with TestClient(app, base_url=origin) as client:

        def terminal(path):
            result = client.get(path).raise_for_status().json()
            return result if result["status"] not in ("queued", "running") else None

        job = (
            client.post(
                root + "/highlights/analysis",
                json={"asset_id": str(asset.id), "full_transcription": False},
            )
            .raise_for_status()
            .json()
        )
        path = root + "/analyses/" + job["id"]
        assert wait(lambda: terminal(path))["status"] == "succeeded"
        assert not calls

        def rank(revision, skip=True):
            return (
                client.post(
                    path + "/highlights",
                    json={"window": {}, "revision": revision, "skip_rejected": skip},
                )
                .raise_for_status()
                .json()
            )

        result = rank(0)
        pick = result["items"][0]
        short = (
            client.post(
                path + "/shorts",
                json={
                    "candidate_ids": [pick["id"]],
                    "revision": result["revision"],
                    "style": {"name": "Tracked", "camera": "auto"},
                },
            )
            .raise_for_status()
            .json()["items"][0]["short"]
        )
        child = short["project_id"]
        revision = short["revision"]
        url = f"/api/projects/{child}/workflows"
        run = (
            client.post(
                url + "/media",
                json={
                    "asset_id": str(asset.id),
                    "revision": revision,
                    "request_id": str(uuid4()),
                    "action": {
                        "kind": "clip_speech",
                        "start_us": pick["start_us"],
                        "end_us": pick["end_us"],
                    },
                },
            )
            .raise_for_status()
            .json()
        )
        task = url + "/" + run["id"]
        assert wait(lambda: terminal(task))["status"] == "approval"
        short_url = root + "/shorts/" + child
        payload = {"run_id": run["id"], "revision": revision}
        assert client.put(short_url + "/captions", json=payload).is_error and not calls
        client.post(
            task + "/tasks/analysis/approve",
            headers={"origin": origin, "sec-fetch-site": "same-origin"},
        ).raise_for_status()
        assert wait(lambda: terminal(task))["status"] == "succeeded"
        assert calls == [pick["end_us"] - pick["start_us"]]
        saved = (
            client.put(short_url + "/captions", json=payload).raise_for_status().json()
        )
        assert saved["captioned"] and saved["revision"] == revision + 1
        assert client.put(short_url + "/captions", json=payload).status_code == 409
        assert (
            client.get(f"/api/projects/{child}/timeline/state").json()["timeline"][
                "text"
            ][0]["text"]
            == "Opening line."
        )
        client.put(
            short_url + "/review",
            json={"revision": saved["revision"], "review": "rejected"},
        ).raise_for_status()
        filtered = rank(result["revision"])
        assert not filtered["items"] and "Rejected" in filtered["reason"]
        assert rank(filtered["revision"], False)["items"][0]["id"] == pick["id"]

import asyncio
from pathlib import Path
from time import monotonic, sleep
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from reelio_api.main import app
from reelio_api.projects import get_project_store
from reelio_api.typography import get_transcription_jobs
from reelio_core.models import MediaAsset, ProjectSettings, WordTiming
from reelio_core.store import ProjectStore
from reelio_transcribe.jobs import TranscriptionFailed, TranscriptionJobs
from reelio_transcribe.models import Transcript, TranscriptSegment


@pytest.fixture
def caption_client(tmp_path, monkeypatch):
    store = ProjectStore(tmp_path / "projects")
    jobs = TranscriptionJobs(tmp_path / "models")
    project = store.create("Transcription", ProjectSettings())
    asset = MediaAsset(
        filename="voice.wav",
        kind="audio",
        duration_us=2_000_000,
        has_audio=True,
    )
    monkeypatch.setattr("reelio_core.store.probe_media", lambda *_: asset)

    async def stream():
        yield b"audio source"

    asyncio.run(store.import_media(project.id, asset.filename, stream()))
    monkeypatch.setitem(app.dependency_overrides, get_project_store, lambda: store)
    monkeypatch.setitem(app.dependency_overrides, get_transcription_jobs, lambda: jobs)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        yield client, store, project.id, asset.id


def complete(client, root, job_id):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        status = client.get(f"{root}/transcriptions/{job_id}").json()
        if status["status"] in {"succeeded", "failed"}:
            return status
        sleep(0.02)
    pytest.fail("The transcription job did not reach a terminal state.")


def test_transcript_cache_edit_filter_generation_and_shared_revision(
    caption_client, monkeypatch
):
    client, store, project_id, asset_id = caption_client
    root = f"/api/projects/{project_id}"
    calls = []

    def transcribe(
        executable, args, deadline, *, source=None, worker=False, cancelled=None
    ):
        calls.append((args, worker))
        if not worker:
            assert source.read() == b"audio source"
            Path(args[-1]).write_bytes(b"extracted audio")
            return
        assert Path(args[2]).read_bytes() == b"extracted audio"
        assert "--allow-download" not in args
        assert args[args.index("--device") + 1] == "cpu"
        document = Transcript(
            id=UUID(args[5]),
            asset_id=UUID(args[6]),
            model="tiny",
            language="es",
            duration_us=2_000_000,
            segments=(
                TranscriptSegment(
                    text="Hola",
                    start_us=100_000,
                    end_us=700_000,
                    words=(WordTiming(text="Hola", start_us=250_000, end_us=650_000),),
                ),
                TranscriptSegment(
                    text="Adiós",
                    start_us=1_000_000,
                    end_us=1_900_000,
                    words=(
                        WordTiming(text="Adiós", start_us=1_100_000, end_us=1_850_000),
                    ),
                ),
            ),
        )
        Path(args[3]).write_text(document.model_dump_json(), encoding="utf-8")

    monkeypatch.setattr("reelio_transcribe.jobs._run", transcribe)
    assert client.get("/api/typography/models").json() == {
        "tiny": 76,
        "base": 146,
        "small": 467,
    }
    assert (
        client.post(
            root + "/transcriptions", json={"asset_id": str(asset_id), "model": "large"}
        ).status_code
        == 422
    )
    request = {"asset_id": str(asset_id)}
    job = client.post(root + "/transcriptions", json=request)
    assert job.status_code == 202
    ready = complete(client, root, job.json()["id"])
    assert ready["status"] == "succeeded" and ready["cached"] is False
    transcript_path = root + f"/transcripts/{ready['transcript_id']}"
    summary = client.get(transcript_path, params={"limit": 1}).json()
    assert summary["next_offset"] == 1 and summary["segments"][0]["words"] == []
    filtered = client.get(
        transcript_path, params={"start_us": 1_000_000, "include_words": "true"}
    ).json()
    assert (
        len(filtered["segments"]) == 1
        and filtered["segments"][0]["words"][0]["text"] == "Adiós"
    )
    assert client.get(transcript_path, params={"start_us": -1}).status_code == 422
    assert (
        client.get(transcript_path, params={"start_us": 10, "end_us": 5}).status_code
        == 422
    )

    cut = client.post(
        root + "/timeline/edits",
        json={
            "revision": 0,
            "edit": {"operation": "add", "asset_id": str(asset_id)},
        },
    )
    assert cut.status_code == 200
    generated = client.post(
        root + "/typography/generate",
        json={
            "revision": 1,
            "transcript_id": ready["transcript_id"],
            "preset": "karaoke",
        },
    )
    assert generated.status_code == 200 and generated.json()["text_count"] == 2
    markdown = client.get(root + "/typography", params={"at_us": 300_000}).json()
    assert len(markdown["spans"]) == 2 and markdown["active"][0]["text"] == "Hola"
    assert markdown["revision"] == 2
    late = client.post(
        root + "/typography",
        json={"revision": 1, "text": "Stale", "start_us": 0, "end_us": 10},
    )
    assert late.status_code == 409
    element_id = markdown["elements"][0]["id"]
    styled = client.post(
        root + f"/typography/{element_id}/style",
        json={"revision": 2, "preset": "podcast"},
    )
    assert styled.json()["revision"] == 3
    assert (
        ProjectStore(store.root)
        .timeline_state(project_id)
        .timeline.text[0]
        .style.background
        == "#202038"
    )
    assert (
        client.post(root + "/timeline/undo", json={"revision": 3}).json()["timeline"][
            "text"
        ][0]["style"]["effect"]
        == "karaoke"
    )
    assert (
        client.post(root + "/timeline/redo", json={"revision": 4}).json()["timeline"][
            "text"
        ][0]["style"]["background"]
        == "#202038"
    )

    segment_id = summary["segments"][0]["id"]
    correction = client.patch(
        transcript_path + f"/segments/{segment_id}",
        json={"revision": 0, "text": "¡Hola!"},
    )
    assert correction.status_code == 200 and correction.json()["revision"] == 1
    assert client.get(root + "/typography").json()["elements"][0]["text"] == "Hola"
    stale = client.patch(
        transcript_path + f"/segments/{segment_id}",
        json={"revision": 0, "text": "Stale"},
    )
    assert stale.status_code == 409
    assert (
        client.post(
            root + "/typography/generate",
            json={
                "revision": 5,
                "transcript_id": ready["transcript_id"],
                "transcript_revision": 0,
                "replace": True,
            },
        ).status_code
        == 409
    )
    repeated = client.post(root + "/transcriptions", json=request).json()
    assert complete(client, root, repeated["id"])["cached"] is True
    assert len(calls) == 2
    assert client.get(transcript_path).json()["segments"][0]["text"] == "¡Hola!"


def test_failed_transcription_cleans_staging_and_leaves_api_available(
    caption_client, monkeypatch
):
    client, store, project_id, asset_id = caption_client
    root = f"/api/projects/{project_id}"

    def fail(*args, **kwargs):
        raise TranscriptionFailed("The test model is unavailable.")

    monkeypatch.setattr("reelio_transcribe.jobs._run", fail)
    queued = client.post(
        root + "/transcriptions", json={"asset_id": str(asset_id)}
    ).json()
    failed = complete(client, root, queued["id"])
    assert failed["status"] == "failed" and "unavailable" in failed["error"]
    assert not list(store.transcripts_directory(project_id).iterdir())
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get(root + "/timeline").json() == {"schema_version": 1, "tracks": []}

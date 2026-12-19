import shutil
import subprocess
from time import monotonic, sleep
from uuid import UUID, uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from reelio_api.main import app
from reelio_api.projects import get_project_store
from reelio_intelligence import engine, vision
from reelio_intelligence.models import ClipSpeech, Search
from reelio_intelligence.ranking import PROFILES
from reelio_workflow.models import Workflow

ORIGIN = "http://127.0.0.1"
EDITOR = {"origin": ORIGIN, "sec-fetch-site": "same-origin"}


def test_no_unscoped_tasks_or_unbounded_transcription():
    with pytest.raises(ValidationError):
        Workflow(
            name="invalid",
            revision=0,
            request_id=uuid4(),
            tasks=[{"id": "index", "action": {"kind": "media_index"}}],
        )
    for start, end in [(0, 121000000), (1, 1), (20, 1), (-1, 3)]:
        with pytest.raises(ValidationError):
            ClipSpeech(start_us=start, end_us=end)
    with pytest.raises(ValidationError):
        Search(track=1)
    with pytest.raises(ValidationError):
        Search(limit=500)


def test_subject_continuity_with_reentry_and_changed_appearance():
    image = np.zeros((100, 100, 3), dtype=np.uint8)
    image[:, :50, 0] = 255
    image[:, 50:, 1] = 255
    state = {"count": 0}

    def track(time, scene, x):
        return vision.associate(
            state, image, [("face", (x, 0.25, 0.25, 0.3))], time, scene
        )[0].track

    assert track(0, 1, 0.1) == track(250000, 1, 0.14) == track(5000000, 3, 0.19)
    assert track(6000000, 4, 0.6) == 2
    assert track(20000000, 5, 0.6) == 3
    assert vision.compare(image, image)[0] is False


@pytest.fixture
def media(tmp_path, ffprobe):
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg required")
    path = tmp_path / "index.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=red:s=320x180:r=12:d=4,drawbox=x=20:y=40:w=80:h=70:c=white:t=fill[a];color=blue:s=320x180:r=12:d=8[b];testsrc2=s=320x180:r=12:d=4[c];color=yellow:s=320x180:r=12:d=2[d];[a][b][c][d]concat=n=4:v=1:a=0",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=500:duration=6,adelay=4000,apad=whole_dur=18",
            "-threads",
            "1",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            path,
        ],
        check=True,
    )
    with TestClient(app, base_url=ORIGIN) as client:
        project = client.post("/api/projects", json={"name": "Index"}).json()["id"]
        root = f"/api/projects/{project}"
        asset = (
            client.post(
                root + "/assets?filename=video.mp4",
                headers={"content-type": "application/octet-stream"},
                content=path.read_bytes(),
            )
            .raise_for_status()
            .json()["id"]
        )
        yield client, root, asset


def submit(media, action):
    client, root, asset = media
    url = root + "/workflows/media"
    spec = {
        "request_id": str(uuid4()),
        "asset_id": asset,
        "revision": 0,
        "action": action,
    }
    run = client.post(url, json=spec).raise_for_status().json()
    assert client.post(url, json=spec).json()["id"] == run["id"]
    return root + "/workflows/" + run["id"]


def wait(client, path, status="succeeded"):
    deadline = monotonic() + 40
    while monotonic() < deadline:
        result = client.get(path).raise_for_status().json()
        if result["status"] != "running":
            assert result["status"] == status, result["tasks"]["analysis"]["message"]
            return result["tasks"]["analysis"]
        sleep(0.05)
    pytest.fail("Analysis timeout")


def search(media, **body):
    client, root, asset = media
    return (
        client.post(root + "/workflows/media/search", json={"asset_id": asset, **body})
        .raise_for_status()
        .json()
    )


def test_local_index_profiles_and_cache(media, monkeypatch):
    client, root, asset = media

    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected speech or repeated frame decoding")

    monkeypatch.setattr(engine, "SpeechWorker", forbidden)
    monkeypatch.setattr(vision, "ocr_program", lambda: None)
    path = submit(media, {"kind": "media_index"})
    index = wait(client, path)["artifact"]
    assert index["warnings"] and index["highlights"]
    assert 18 < index["frames"] < 72
    page = search(media, timeline=True, limit=50)
    moments = [item["evidence"] for item in page["matches"]]
    assert all(a["end_us"] == b["start_us"] for a, b in zip(moments, moments[1:]))
    assert moments[-1]["end_us"] == 18_000_000
    cuts = [m["start_us"] for m in moments if "cut" in m["events"]]
    assert {4_000_000, 12_000_000, 16_000_000} <= set(cuts)
    first = moments[0]
    assert first["subjects"] and first["saliency"][0] < 0.5
    assert first["silence_fraction"] > 0.9 and first["energy_dbfs"] < -60
    assert max(m["motion"] for m in moments) > 0.1
    assert (
        search(media, query="Find the quiet red scene")["matches"][0]["evidence"][
            "start_us"
        ]
        < 4_000_000
    )
    blue = search(media, query="blue")["matches"][0]
    assert 4_000_000 <= blue["evidence"]["start_us"] < 12_000_000
    assert search(media, query="aardvark")["matches"] == []
    assert search(media, track=first["subjects"][0]["track"], timeline=True)["matches"]
    assert (
        search(media, timeline=True, after_us=16_000_000)["matches"][0]["start_us"]
        == 16_000_000
    )
    monkeypatch.setattr(engine, "decode_frames", forbidden)
    assert len(PROFILES) == 7
    for profile in PROFILES:
        result = search(media, profile=profile)["matches"][0]
        assert (
            result["end_us"] - result["start_us"]
            == min(18, PROFILES[profile][1]) * 1_000_000
        )
    again = submit(media, {"kind": "media_index", "profile": "anime"})
    assert wait(client, again)["cached"]
    selected = (
        client.post(
            root + "/workflows",
            json={
                "name": "Visual selection",
                "revision": 0,
                "request_id": str(uuid4()),
                "tasks": [
                    {"id": "source", "action": {"kind": "import", "asset_id": asset}},
                    {
                        "id": "analysis",
                        "needs": ["source"],
                        "action": {"kind": "media_index", "ocr": False},
                    },
                    {
                        "id": "pick",
                        "needs": ["analysis"],
                        "action": {"kind": "select", "duration_us": 1_000_000},
                    },
                    {"id": "apply", "needs": ["pick"], "action": {"kind": "edit"}},
                ],
            },
        )
        .raise_for_status()
        .json()
    )
    selected_path = root + "/workflows/" + selected["id"]
    index = wait(client, selected_path, "approval")
    assert index["cached"]
    pick = client.get(selected_path).json()["tasks"]["pick"]["artifact"]
    assert (
        pick["start_us"]
        <= index["artifact"]["highlights"][0]["match_us"]
        < pick["end_us"]
    )
    assert client.get(root + "/snapshot").json()["revision"] == 0
    other = client.post("/api/projects", json={"name": "Other"}).json()["id"]
    assert (
        client.post(f"/api/projects/{other}/workflows/media/search", json={}).json()[
            "matches"
        ]
        == []
    )
    original = get_project_store().media_path(UUID(root.split("/")[-1]), UUID(asset))
    original.touch()
    assert search(media)["matches"] == []


def test_approved_clip_only_transcription(media, monkeypatch):
    from reelio_core.models import TimedText

    client, root, _ = media
    wait(client, submit(media, {"kind": "media_index", "ocr": False}))
    calls = []

    class Worker:
        def __init__(self, cache, options, control):
            assert not options.allow_download

        def transcribe(self, path, length, asset):
            import wave

            with wave.open(str(path)) as wav:
                assert wav.getnframes() == 32000 and length == 2000000
            calls.append(length)
            return (
                TimedText(
                    text="Is it snowing?",
                    start_us=300000,
                    end_us=1900000,
                    words=(
                        {"text": "snowing?", "start_us": 1100000, "end_us": 1900000},
                    ),
                ),
            )

        def close(self):
            pass

    monkeypatch.setattr(engine, "SpeechWorker", Worker)
    action = {"kind": "clip_speech", "start_us": 5_000_000, "end_us": 7_000_000}
    for cached in [False, True]:
        path = submit(media, action)
        assert not wait(client, path, "approval")["approved"]
        url = path + "/tasks/analysis/approve"
        assert (
            client.post(url, headers={**EDITOR, "x-reelio-client": "mcp"}).status_code
            == 403
        )
        client.post(url, headers=EDITOR).raise_for_status()
        task = wait(client, path)
        assert task["cached"] == cached
        assert task["artifact"]["segments"][0]["start_us"] == 5300000
        assert task["artifact"]["questions"] == 1
    assert calls == [2000000]
    result = search(media, query="where is it snowing")["matches"][0]
    assert result["dialogue"] == "Is it snowing?"
    assert result["match_us"] == 6_100_000


def test_ocr_real_when_available():
    if not vision.ocr_program():
        pytest.skip("Optional Tesseract")
    cv2 = pytest.importorskip("cv2")
    frame = np.zeros((180, 320, 3), dtype=np.uint8)
    cv2.putText(
        frame, "REELIO", (30, 112), cv2.FONT_HERSHEY_SIMPLEX, 2, (255, 255, 255), 3
    )
    assert "REELIO" in vision.read_text(frame, vision.ocr_program())


def test_deep_index_requires_local_models(media, monkeypatch):
    client, _, _ = media
    monkeypatch.delenv("REELIO_CLIP_DIR", raising=False)
    path = submit(media, {"kind": "media_index", "deep": True})
    wait(client, path, "approval")
    client.post(path + "/tasks/analysis/approve", headers=EDITOR).raise_for_status()
    assert "CLIP_DIR" in wait(client, path, "failed")["message"]
    assert search(media)["indexed"] == []


def test_real_clip_search_when_configured(media):
    import os

    if not os.getenv("REELIO_CLIP_DIR"):
        pytest.skip("Optional local CLIP model")
    client, _, _ = media
    path = submit(media, {"kind": "media_index", "ocr": False, "deep": True})
    wait(client, path, "approval")
    client.post(path + "/tasks/analysis/approve", headers=EDITOR).raise_for_status()
    index = wait(client, path)["artifact"]
    assert index["embedding"] == "clip"
    hits = search(media, query="a television test pattern with many stripes")
    assert hits["matches"], hits
    assert 12000000 <= hits["matches"][0]["evidence"]["start_us"] < 16000000
    assert search(media, query="a television test pattern with many stripes") == hits


def test_interrupted_index_reuses_last_complete_chunk(media, monkeypatch):
    from reelio_core.errors import InvalidEdit

    client, _, _ = media
    decode = engine.decode_frames
    positions = []

    def stop_at_second_chunk(*args):
        positions.append(args[5])
        if len(positions) == 2:
            raise InvalidEdit("fixture interruption")
        return decode(*args)

    monkeypatch.setattr(engine, "decode_frames", stop_at_second_chunk)
    path = submit(media, {"kind": "media_index", "ocr": False})
    assert "fixture interruption" in wait(client, path, "failed")["message"]
    assert search(media)["indexed"] == []
    client.post(path + "/control/resume").raise_for_status()
    task = wait(client, path)
    assert task["attempts"] == 2
    assert positions == [0, 16_000_000, 16_000_000]
    resumed = search(media, timeline=True, after_us=16_000_000)["matches"][0]
    assert "cut" in resumed["evidence"]["events"]


def test_no_optional_engines_required(media, monkeypatch):
    client, _, _ = media
    monkeypatch.setattr(vision, "face_detector", lambda: None)
    monkeypatch.setattr(vision, "ocr_program", lambda: None)
    task = wait(client, submit(media, {"kind": "media_index"}))
    assert len(task["artifact"]["warnings"]) == 2
    assert task["artifact"]["embedding"] == "concepts"
    assert search(media, query="silent yellow")["matches"][0]["match_us"] >= 16_000_000

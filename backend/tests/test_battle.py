import json
import subprocess
from time import monotonic, sleep
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from reelio_api.battle import contact_start, snap_end
from reelio_api.main import app
from reelio_core.battle import Direction, direct


def wait(client, path):
    start = monotonic()
    while monotonic() - start < 120:
        state = client.get(path).raise_for_status().json()
        if state["status"] == "succeeded":
            return state
        assert state["status"] not in ("failed", "cancelled"), state.get("tasks", state)
        sleep(0.15)
    pytest.fail("Timed out")


def test_looping_beat_sync():
    beats = (200000, 930000)
    assert snap_end(3000000, beats, 1000000) == 2930000
    assert snap_end(1310000, beats, 1000000) == 1200000
    assert snap_end(1500000, beats, 1000000) == 1500000


def test_contact_cue_tracks_a_beat_shortened_take():
    # A 1 s take snapped to 930 ms puts the 55% contact at 511.5 ms.
    start, end = 0, snap_end(1_000_000, (930_000,), 1_000_000)
    assert end == 930_000
    assert contact_start(start, end) == 511_500


def test_choreography():
    d = Direction(world="peaks", brief="Vey attacks from above")
    board = direct(d)
    assert board.scenes[1].action == "vault" and board.scenes[1].lead == "right"
    assert "fracture" not in board.story
    assert board != direct(Direction())


def test_duel(tmp_path, ffprobe, wav_bytes, png_bytes):
    pytest.importorskip("cv2")
    with TestClient(app, base_url="http://127.0.0.1") as c:
        project = (
            c.post(
                "/api/projects",
                json={
                    "name": "Last light",
                    "settings": {"frame_rate": {"numerator": 24, "denominator": 1}},
                },
            )
            .raise_for_status()
            .json()
        )
        root = "/api/projects/" + project["id"]

        def upload(name, data):
            return (
                c.post(
                    root + "/assets",
                    params={"filename": name},
                    headers={"Content-Type": "application/octet-stream"},
                    content=data,
                )
                .raise_for_status()
                .json()["id"]
            )

        def post(route, **kwargs):
            r = c.post(root + "/battle/" + route, json=kwargs)
            assert r.is_success, r.text[:500]
            return r.json()

        board = post("plan", aspect="21:9", style="cinematic")
        board["direction"]["left"]["reference_id"] = upload("costume.png", png_bytes)
        board["impact_id"] = board["music_id"] = upload("silent.wav", wav_bytes)
        for b in board["scenes"]:
            b["seconds"] = 1
        for aspect in ("16:9", "9:16", "21:9"):
            board["direction"]["aspect"] = aspect
            art = post("frames", **board)
            assert len(art["sheets"]) == 2 and len(set(art["frames"])) == 6
        assert post("save", revision=0, board=board)["revision"] == 1
        assert c.get(root + "/timeline/state").json()["timeline"]["battle"] == board

        def render(**kwargs):
            run = post("generate", request_id=str(uuid4()), **kwargs)
            return wait(c, root + "/workflows/" + run["id"])

        run = render(revision=1)
        rid = run["id"]
        report = c.get(root + "/battle/" + rid + "/review").raise_for_status().json()
        assert all(
            i["origin"] == "procedural" and i["motion"] > 0 and not i["issues"]
            for i in report
        ), report
        original = post(rid + "/assemble", revision=1)
        assert len(original["timeline"]["audio"]["tracks"]) == 2
        assert len(original["timeline"]["camera"]) == 4
        board["scenes"][1]["action"] = "vault"
        post("save", board=board, revision=2)
        assert (
            c.post(
                root + "/battle/" + rid + "/assemble", json={"revision": 3}
            ).status_code
            == 409
        )
        bad = c.post(
            root + "/battle/generate",
            json=dict(
                revision=3, request_id=str(uuid4()), previous=rid, regenerate=[2]
            ),
        )
        assert bad.is_error
        new = render(revision=3, previous=rid, regenerate=[1])
        for name, task in new["tasks"].items():
            assert task["artifact"]["reused"] == (name != "scene2")
            assert (
                task["artifact"]["asset_id"]
                == run["tasks"][name]["artifact"]["asset_id"]
            ) == (name != "scene2")
        target = new["id"] + "/assemble"
        cut = post(target, revision=3)
        assert post(target, revision=3) == cut
        assert cut["revision"] == 4
        assert (
            c.post(
                root + "/battle/save", json={"revision": 3, "board": board}
            ).status_code
            == 409
        )
        job = (
            c.post(root + "/exports", json={"revision": 4, "mode": "eco"})
            .raise_for_status()
            .json()
        )
        path = root + "/exports/" + job["id"]
        wait(c, path)
        out = tmp_path / "duel.mp4"
        out.write_bytes(c.get(path + "/video").raise_for_status().content)
        streams = {
            s["codec_type"]: s
            for s in json.loads(
                subprocess.check_output(
                    [ffprobe, "-v", "error", "-show_streams", "-of", "json", out]
                )
            )["streams"]
        }
        assert streams["video"]["width"] == 1680 and streams["video"]["height"] == 720
        assert int(streams["video"]["nb_frames"]) == 144
        assert abs(float(streams["audio"]["duration"]) - 6) < 0.05
        subprocess.run(
            ["ffmpeg", "-v", "error", "-xerror", "-i", out, "-f", "null", "-"],
            check=True,
        )
        assert (
            c.post(root + "/timeline/undo", json={"revision": 4}).json()["timeline"][
                "tracks"
            ]
            == original["timeline"]["tracks"]
        )
        clip = original["timeline"]["tracks"][0]["clips"][0]
        manual = c.post(
            root + "/timeline/edits",
            json={
                "revision": 5,
                "edit": {
                    "operation": "trim",
                    "clip_id": clip["id"],
                    "source_start_us": 50000,
                    "source_end_us": clip["source_end_us"],
                },
            },
        )
        assert manual.is_success, manual.text
        assert (
            c.post(root + "/battle/" + target, json={"revision": 6}).status_code == 409
        )


@pytest.mark.parametrize("aspect,size", [("16:9", (1280, 720)), ("9:16", (720, 1280))])
def test_battle_framing(aspect, size, tmp_path, ffprobe):
    with TestClient(app, base_url="http://127.0.0.1") as c:
        pid = (
            c.post("/api/projects", json={"name": "Aspect check"})
            .raise_for_status()
            .json()["id"]
        )
        root = "/api/projects/" + pid
        board = (
            c.post(
                root + "/battle/plan",
                json={"aspect": aspect, "world": "peaks", "lighting": "storm"},
            )
            .raise_for_status()
            .json()
        )
        board["scenes"] = [dict(board["scenes"][1], seconds=1)]
        c.post(
            root + "/battle/save", json={"revision": 0, "board": board}
        ).raise_for_status()
        rid = (
            c.post(
                root + "/battle/generate",
                json={"revision": 1, "request_id": str(uuid4())},
            )
            .raise_for_status()
            .json()["id"]
        )
        wait(c, root + "/workflows/" + rid)
        c.post(
            root + "/battle/" + rid + "/assemble", json={"revision": 1}
        ).raise_for_status()
        job = (
            c.post(root + "/exports", json={"revision": 2, "mode": "eco"})
            .raise_for_status()
            .json()
        )
        path = root + "/exports/" + job["id"]
        wait(c, path)
        output = tmp_path / "framing.mp4"
        output.write_bytes(c.get(path + "/video").raise_for_status().content)
        streams = json.loads(
            subprocess.check_output(
                [
                    ffprobe,
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_streams",
                    "-of",
                    "json",
                    output,
                ]
            )
        )["streams"]
        assert (streams[0]["width"], streams[0]["height"]) == size

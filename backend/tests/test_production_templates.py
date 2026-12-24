"""Exercise the shared registry through FastAPI with real, isolated video assets."""

import json
import shutil
import subprocess
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from reelio_api import projects
from reelio_api.main import app
from reelio_core.models import ProjectSettings, TextElement
from reelio_core.template_registry import TEMPLATES

ASSETS = Path(__file__).resolve().parents[2] / "frontend/src/assets"


@pytest.fixture
def source(tmp_path, ffprobe):
    project = projects.store.create("Template fixture", ProjectSettings())
    files = [tmp_path / name for name in ("main.mp4", "second.mp4")]
    for path in files:
        shutil.copyfile(ASSETS / "clean-cut-before.mp4", path)
    main, second = projects.store.import_generated(project.id, files, lambda: None)
    with TestClient(app, base_url="http://127.0.0.1") as api:
        yield api, f"/api/projects/{project.id}/clipping", str(main.id), str(second.id)


def create(source, key, **plan):
    api, root, asset, _ = source
    response = api.post(
        root + "/whole",
        json={
            "asset_id": asset,
            "plan": {
                "revision": 0,
                "template_id": key,
                "output": {"width": 720},
                **plan,
            },
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["items"][0]["short"]


def timeline(api, child):
    return api.get(f"/api/projects/{child}/timeline/state").json()["timeline"]


def test_all_registered_looks_compile_and_have_playable_examples(source, ffprobe):
    api, root, asset, second = source
    entries = api.get(root + "/templates").json()
    assert {t["id"] for t in entries} == set(TEMPLATES)
    for item in entries:
        key = item["id"]
        files = list(ASSETS.rglob(f"{key}.mp4"))
        assert len(files) == 1, key
        info = json.loads(
            subprocess.check_output(
                [
                    ffprobe,
                    "-v",
                    "error",
                    "-of",
                    "json",
                    "-select_streams",
                    "v:0",
                    "-show_streams",
                    files[0],
                ]
            )
        )
        assert int(info["streams"][0]["nb_frames"]) > 1, key
        draft = create(
            source,
            key,
            **({"facecam_id": second} if item["composition"] == "facecam" else {}),
        )
        t = timeline(api, draft["project_id"])
        assert t["production"]["key"] == key
        assert t["production"]["width"] == 720
        assert draft["analysis_id"] is None
        assert draft["duration_us"] >= 7_000_000
        clips = t["tracks"][0]["clips"]
        cursor = 0
        for clip in clips:
            assert clip["asset_id"] == asset
            assert clip["source_start_us"] == cursor
            cursor = clip["source_end_us"]
        assert cursor == 7_000_000
        if item["style"]["transitions"] and len(clips) > 1:
            assert len(t["transitions"]) == len(clips) - 1
        if key == "full-screen-crop":
            assert t["production"]["layout"]["framing"] == "fill"


def test_batch_preflight_rejects_foreign_or_stale_children_before_writing(source):
    api, root, _, _ = source
    first = create(source, "classic-blur")
    second = create(source, "dynamic-fill")
    target = {"project_id": first["project_id"], "revision": first["revision"]}
    for invalid, status in [
        ({"project_id": str(uuid4()), "revision": 0}, 404),
        ({"project_id": second["project_id"], "revision": second["revision"] + 1}, 409),
    ]:
        reply = api.put(
            root + "/templates",
            json={
                "items": [target, invalid],
                "look": {"template_id": "standstill-source"},
            },
        )
        assert reply.status_code == status, reply.text
        assert (
            api.get(root + "/shorts/" + target["project_id"]).json()["revision"]
            == first["revision"]
        )


def test_switch_preserves_splits_and_attaches_custom_media(source):
    api, root, asset, other = source
    draft = create(source, "classic-blur")
    child = draft["project_id"]
    clip = timeline(api, child)["tracks"][0]["clips"][0]
    split = api.post(
        f"/api/projects/{child}/timeline/edits",
        json={
            "revision": draft["revision"],
            "edit": {
                "operation": "split",
                "clip_id": clip["id"],
                "timeline_time_us": 3_000_000,
            },
        },
    )
    assert split.status_code == 200, split.text
    cuts = split.json()["timeline"]["tracks"]
    assert len(cuts[0]["clips"]) == 2
    manual = TextElement(
        text="Keep my lower third", start_us=1_000_000, end_us=2_000_000
    )
    projects.store.edit_timeline(
        UUID(child),
        split.json()["revision"],
        lambda p: p.timeline.model_copy(update={"text": (manual,)}),
    )

    def apply(**look):
        current = api.get(root + "/shorts/" + child).json()
        reply = api.put(
            root + "/templates",
            json={
                "items": [{"project_id": child, "revision": current["revision"]}],
                "look": look,
            },
        )
        assert reply.status_code == 200, reply.text
        t = timeline(api, child)
        assert t["tracks"] == cuts
        assert t["text"] == [manual.model_dump(mode="json")]
        return t

    edited = apply(template_id="recap-montage", hook="Testing the new cut")
    assert edited["transitions"] and edited["motion"]
    custom = apply(background={"mode": "video", "asset_id": other, "width": 720})
    assert custom["background"]["asset_id"] == other
    assert edited["motion"] == custom["motion"]
    restored = apply(template_id="classic-blur")
    assert not restored.get("motion") and not restored.get("transitions")
    assert restored["background"]["mode"] == "blur"


def test_canvas_batch_preserves_template_and_cuts(source):
    from reelio_render.ffmpeg import build_plan

    api, root, _, _ = source
    drafts = [
        create(source, key, canvas={"aspect": "4:5", "edge": 720})
        for key in ("classic-blur", "full-screen-crop")
    ]
    items = [dict(project_id=d["project_id"], revision=d["revision"]) for d in drafts]
    before = [timeline(api, d["project_id"]) for d in drafts]
    assert all(d["canvas"]["aspect"] == "4:5" for d in drafts)
    response = api.put(
        root + "/templates",
        json={"items": items, "look": {"canvas": {"aspect": "3:2", "edge": 720}}},
    ).raise_for_status()
    for old, draft in zip(before, response.json()["items"], strict=True):
        saved = projects.store.load(UUID(draft["project_id"]))
        assert draft["canvas"]["aspect"] == "3:2"
        assert saved.timeline.model_dump(mode="json")["tracks"] == old["tracks"]
        assert saved.timeline.production.key == old["production"]["key"]
        assert build_plan(saved).resolution.model_dump() == {
            "width": 1080,
            "height": 720,
        }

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


def test_step_short_boundaries_and_render(source, tmp_path, ffprobe):
    from reelio_render.ffmpeg import build_plan, render_mp4

    api, root, _, _ = source
    draft = create(
        source, "classic-blur", canvas={"aspect": "custom", "width": 320, "height": 320}
    )
    other = create(source, "full-screen-crop")
    child = draft["project_id"]
    url = f"{root}/shorts/{child}"
    before = timeline(api, child)
    length = draft["duration_us"]

    def step(edge, seconds, rev):
        return api.put(
            url + "/duration", json={"edge": edge, "seconds": seconds, "revision": rev}
        )

    revision = draft["revision"]
    assert step("start", 1, revision).status_code == 422
    assert step("end", 1, revision).status_code == 422
    assert step("start", 2, revision).status_code == 422
    assert step("start", True, revision).status_code == 422
    first = step("start", -1, revision).raise_for_status().json()
    assert first["start_us"] == 1_000_000 and first["end_us"] == length
    assert first["review"] == "pending" and first["duration_us"] == length - 1_000_000
    assert step("end", -1, revision).status_code == 409
    both = step("end", -1, first["revision"]).raise_for_status().json()
    assert both["start_us"] == 1_000_000 and both["end_us"] == length - 1_000_000
    assert api.get(url).json()["duration_us"] == length - 2_000_000
    assert (
        api.get(root + "/shorts/" + other["project_id"]).json()["revision"]
        == other["revision"]
    )

    project = projects.store.load(UUID(child))
    output = tmp_path / "trimmed.mp4"
    render_mp4(
        build_plan(project),
        lambda asset: projects.store.media_path(project.id, asset),
        output,
    )
    streams = json.loads(
        subprocess.check_output(
            [ffprobe, "-v", "error", "-show_streams", "-of", "json", output]
        )
    )["streams"]
    assert {s["codec_type"] for s in streams} == {"audio", "video"}
    assert all(
        abs(float(s["duration"]) - both["duration_us"] / 1e6) < 0.05 for s in streams
    )

    earlier = step("start", 1, both["revision"]).raise_for_status().json()
    assert earlier["start_us"] == 0 and earlier["end_us"] == length - 1_000_000
    restored = step("end", 1, earlier["revision"]).raise_for_status().json()
    assert restored["duration_us"] == length
    assert timeline(api, child) == before


def test_duration_step_keeps_inner_cuts_and_shifts_transitions(source):
    from reelio_core.cut import SplitClip, apply_cut
    from reelio_core.motion_models import Transition

    api, root, _, _ = source
    draft = create(source, "classic-blur")
    child = UUID(draft["project_id"])

    def split(project):
        for at in (500_000, 3_000_000):
            cut = project.timeline.tracks[0].clips[-1]
            t = apply_cut(project, SplitClip(clip_id=cut.id, timeline_time_us=at))
            project = project.model_copy(update={"timeline": t})
        clips = t.tracks[0].clips
        joins = tuple(
            Transition(from_clip_id=a.id, to_clip_id=b.id, duration_us=200_000)
            for a, b in zip(clips, clips[1:])
        )
        return t.model_copy(update={"transitions": joins})

    state = projects.store.edit_timeline(child, draft["revision"], split)
    path = f"{root}/shorts/{child}/duration"
    changed = (
        api.put(path, json={"revision": state.revision, "edge": "start", "seconds": -1})
        .raise_for_status()
        .json()
    )
    trimmed = timeline(api, child)
    clips = trimmed["tracks"][0]["clips"]
    assert [c["timeline_start_us"] for c in clips] == [0, 2_000_000]
    assert clips[0]["source_start_us"] == 1_000_000
    assert len(trimmed["transitions"]) == 1
    assert changed["duration_us"] == draft["duration_us"] - 1_000_000
    undo = (
        api.post(
            f"/api/projects/{child}/timeline/undo",
            json={"revision": changed["revision"]},
        )
        .raise_for_status()
        .json()
    )
    assert undo["timeline"] == state.timeline.model_dump(mode="json")

import json
import shutil
import subprocess
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from reelio_api.main import app
from reelio_api.projects import get_project_store
from reelio_core.errors import EditConflict, InvalidEdit
from reelio_core.models import FrameRate, ProjectSettings, Resolution
from reelio_core.motion_models import Keyframe, Transform
from reelio_core.scene import TEMPLATES, default_board, edit_scenes, make_scene
from reelio_core.scene_models import (
    Background,
    Brand,
    Layer,
    Scene,
    SceneTransition,
    TemplateOptions,
)
from reelio_core.store import ProjectStore
from reelio_render.ffmpeg import build_plan, render_mp4


@pytest.fixture
def scene_project(tmp_path):
    store = ProjectStore(tmp_path)
    return store, store.create(
        "Canvas",
        ProjectSettings(
            resolution=Resolution(width=320, height=180),
            frame_rate=FrameRate(numerator=10, denominator=1),
        ),
    )


def test_scene_schema_rejects_invalid_timing_and_assets(scene_project):
    _, project = scene_project
    with pytest.raises(ValidationError, match="scene content"):
        Scene(
            layers=(
                Layer(
                    kind="text",
                    keyframes=(Keyframe(property="x", offset_us=4_000_000, value=20),),
                ),
            )
        )
    with pytest.raises(ValidationError, match="asset"):
        Layer(kind="image")
    with pytest.raises(ValidationError, match="integer"):
        Scene(duration_us=4.5)
    with pytest.raises(ValidationError, match="must fit"):
        Scene(duration_us=100, transition=SceneTransition())
    assert "scenes" not in project.timeline.model_dump()


def test_revisioned_scene_layers_split_reorder_and_undo(scene_project):
    store, project = scene_project
    first, second = Scene(start_us=500_000), Scene(start_us=4_000_000)
    layer = Layer(
        kind="text",
        text="Title",
        keyframes=(Keyframe(property="x", offset_us=900_000, value=70),),
    )
    app.dependency_overrides[get_project_store] = lambda: store
    try:
        with TestClient(app, base_url="http://127.0.0.1") as client:
            root = f"/api/projects/{project.id}/scenes"

            def post(revision, edit):
                return client.post(
                    root + "/edits", json={"revision": revision, "edit": edit}
                )

            response = post(
                0,
                [
                    {"operation": "create", "scene": first.model_dump(mode="json")},
                    {"operation": "create", "scene": second.model_dump(mode="json")},
                    {
                        "operation": "add_layer",
                        "scene_id": str(first.id),
                        "layer": layer.model_dump(mode="json"),
                    },
                ],
            )
            assert response.status_code == 200, response.text
            assert response.json()["revision"] == 1
            assert (
                post(0, {"operation": "delete", "scene_id": str(first.id)}).status_code
                == 409
            )
            assert (
                post(
                    1,
                    {
                        "operation": "move",
                        "scene_id": str(second.id),
                        "time_us": 550_000,
                    },
                ).status_code
                == 422
            )
            assert (
                post(
                    1,
                    {
                        "operation": "split",
                        "scene_id": str(first.id),
                        "time_us": 1_000_000,
                    },
                ).status_code
                == 200
            )
            left, right, latter = store.load(project.id).timeline.scenes
            assert left.duration_us == 1_000_000
            assert right.start_us == 1_500_000 and right.content_offset_us == 1_000_000
            assert right.layers[0].keyframes == layer.keyframes
            assert right.layers[0].id != left.layers[0].id
            order = [str(item.id) for item in (latter, left, right)]
            assert (
                post(2, {"operation": "reorder", "scene_ids": order}).status_code == 200
            )
            assert [
                scene.start_us for scene in store.load(project.id).timeline.scenes
            ] == [500_000, 3_500_000, 4_500_000]
            page = client.get(root, params={"limit": 1}).json()
            assert page["next_offset"] == 1 and page["scenes"][0]["id"] == str(
                latter.id
            )
    finally:
        app.dependency_overrides.clear()
    store.edit_timeline(project.id, 3, "undo")
    assert store.load(project.id).timeline.scenes == (left, right, latter)
    with pytest.raises(EditConflict):
        store.edit_timeline(project.id, 3, "redo")
    store.edit_timeline(project.id, 4, "redo")
    assert store.load(project.id).timeline.scenes[0].id == second.id


def test_template_storyboard_brand_and_existing_intro(scene_project):
    from reelio_core.scene import ApplySkill, SetBrand

    store, project = scene_project
    settings = Brand(primary="#101A44")
    change = SetBrand(operation="brand", brand=settings)
    options = TemplateOptions(title="Studio", detail="18", duration_us=4_000_000)
    brand = edit_scenes(project, change)
    assert brand.brand == settings
    assert len(TEMPLATES) == 12
    assert (
        make_scene(project, "statistics-showcase", options, 0)
        .layers[-1]
        .motion.properties.to_value
        == 18
    )
    with pytest.raises(InvalidEdit, match="project assets"):
        make_scene(project, "before-and-after", options, 0)
    with pytest.raises(InvalidEdit, match="Capture or import"):
        default_board("website-showcase", options)
    skill = ApplySkill(operation="skill", skill="saas-product-launch", options=options)
    result = edit_scenes(project, skill)
    repeated = edit_scenes(project, skill)
    assert result.storyboard == repeated.storyboard
    assert result.storyboard.target_duration_us == 16_000_000
    assert [item.start_us for item in result.scenes] == [
        0,
        4_000_000,
        8_000_000,
        12_000_000,
    ]
    app.dependency_overrides[get_project_store] = lambda: store
    try:
        with TestClient(app, base_url="http://127.0.0.1") as client:
            response = client.post(
                f"/api/projects/{project.id}/skills/cinematic-intro",
                json={"revision": 0, "title": "No footage"},
            )
            assert response.status_code == 200, response.text
            assert (
                store.load(project.id).timeline.scenes[0].layers[-1].text
                == "No footage"
            )
    finally:
        app.dependency_overrides.clear()


def test_layer_layout_and_bad_batch_are_atomic(scene_project):
    from reelio_core.scene import LayerLayout, LayerTarget, PutScene

    store, project = scene_project
    layers = tuple(Layer(kind="shape", transform=Transform(x=x)) for x in (10, 23, 50))
    scene = Scene(layers=layers)
    create = PutScene(operation="create", scene=scene)
    layout = LayerLayout(
        operation="distribute",
        scene_id=scene.id,
        layer_ids=tuple(item.id for item in layers),
    )
    store.edit_timeline(
        project.id, 0, lambda current: edit_scenes(current, (create, layout))
    )
    assert [
        layer.transform.x for layer in store.load(project.id).timeline.scenes[0].layers
    ] == [10, 30, 50]
    order = LayerTarget(
        operation="order_layer", scene_id=scene.id, layer_id=layers[0].id, index=2
    )
    missing = LayerTarget(operation="delete_layer", scene_id=scene.id, layer_id=uuid4())
    with pytest.raises(InvalidEdit):
        store.edit_timeline(
            project.id, 1, lambda current: edit_scenes(current, (order, missing))
        )
    assert store.timeline_state(project.id).revision == 1


def test_empty_canvas_exports_ordered_layers_transitions_and_audio(
    scene_project, tmp_path, ffprobe, wav_bytes
):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not shutil.which("node") or not shutil.which("google-chrome"):
        pytest.skip("Export integration requires FFmpeg, Node and Chrome.")
    store, project = scene_project
    audio = tmp_path / "tone.wav"
    audio.write_bytes(wav_bytes)
    assets = store.import_generated(project.id, [audio], lambda: None)
    scene = Scene(
        width=320,
        height=180,
        duration_us=500_000,
        background=Background(colour="#FF0000"),
        layers=(
            Layer(
                kind="shape",
                colour="#0000FF",
                radius=0,
                transform=Transform(width=30, height=30),
            ),
            Layer(
                kind="shape",
                colour="#00FF00",
                radius=0,
                transform=Transform(width=15, height=15),
            ),
            Layer(kind="audio", asset_id=assets[0].id),
        ),
    )
    following = Scene(
        width=320,
        height=180,
        start_us=500_000,
        duration_us=500_000,
        background=Background(colour="#0000FF"),
        transition=SceneTransition(duration_us=300_000),
    )
    store.edit_timeline(
        project.id,
        0,
        lambda current: current.timeline.model_copy(
            update={"scenes": (scene, following)}
        ),
    )
    plan = build_plan(store.export_snapshot(project.id, 1))
    output = tmp_path / "canvas.mp4"
    render_mp4(
        plan, lambda asset_id: store.media_path(project.id, asset_id), output, ffmpeg
    )
    streams = json.loads(
        subprocess.check_output(
            [ffprobe, "-v", "error", "-show_streams", "-of", "json", output]
        )
    )["streams"]
    assert (
        streams[0]["width"],
        streams[0]["height"],
        int(streams[0]["nb_frames"]),
    ) == (320, 180, 10)
    assert abs(float(streams[1]["duration"]) - 1) < 0.03

    def pixel(at, x, y):
        raw = subprocess.check_output(
            [
                ffmpeg,
                "-v",
                "error",
                "-ss",
                str(at),
                "-i",
                output,
                "-frames:v",
                "1",
                "-vf",
                f"format=rgb24,crop=1:1:{x}:{y}",
                "-f",
                "rawvideo",
                "-threads",
                "1",
                "-",
            ]
        )
        return tuple(raw)

    assert pixel(0.2, 160, 90)[1] > 200
    assert pixel(0.5, 30, 30)[0] > 200
    assert pixel(0.9, 30, 30)[2] > 200
    assert store.media_path(project.id, assets[0].id).read_bytes() == wav_bytes


@pytest.mark.parametrize(
    ("aspect", "ratio"),
    [("16:9", 16 / 9), ("9:16", 9 / 16), ("1:1", 1), ("4:5", 4 / 5)],
)
def test_scene_plan_uses_each_requested_output_aspect(scene_project, aspect, ratio):
    store, project = scene_project
    scene = Scene(width=320, height=180, duration_us=1_000_000)
    store.edit_timeline(
        project.id,
        0,
        lambda current: current.timeline.model_copy(
            update={"scenes": (scene,), "output_aspect_ratio": aspect},
        ),
    )
    plan = build_plan(store.export_snapshot(project.id, 1))
    assert abs(plan.resolution.width / plan.resolution.height - ratio) < 0.02
    assert plan.motion.frames == 10


def test_split_in_held_video_tail_keeps_a_decodable_source_frame(scene_project):
    from reelio_core.models import MediaAsset
    from reelio_render.scene import scene_videos

    _, project = scene_project
    video = MediaAsset(
        filename="capture.mp4",
        kind="video",
        duration_us=500_000,
        frame_rate=FrameRate(numerator=10, denominator=1),
    )
    layer = Layer(kind="video", asset_id=video.id)
    scene = Scene(
        duration_us=500_000,
        content_offset_us=1_000_000,
        content_duration_us=1_500_000,
        layers=(layer,),
    )
    timeline = project.timeline.model_copy(update={"scenes": (scene,)})
    project = project.model_copy(update={"timeline": timeline, "assets": (video,)})
    staged = scene_videos(project)[layer.id]
    assert (staged.start_us, staged.duration_us) == (400_000, 1)


def test_canvas_reflows_normalized_scene_without_editing_saved_design(scene_project):
    from reelio_core.camera_models import Canvas

    store, project = scene_project
    scene = Scene(width=320, height=180, duration_us=1_000_000)
    store.edit_timeline(
        project.id,
        0,
        lambda current: current.timeline.model_copy(
            update={"scenes": (scene,), "canvas": Canvas(aspect="2:3", edge=720)}
        ),
    )
    snapshot = store.export_snapshot(project.id, 1)
    plan = build_plan(snapshot)
    rendered = plan.motion.scenes[0]
    assert (rendered.width, rendered.height) == (720, 1080)
    assert snapshot.timeline.scenes[0] == scene

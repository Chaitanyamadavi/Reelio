import asyncio
import hashlib
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from typing import get_args
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from reelio_api.main import app
from reelio_api.projects import get_project_store
from reelio_api.visual import SegmentationJobs, SegmentRequest
from reelio_core.camera_models import CameraEffect, CameraKeyframe, Region
from reelio_core.cut import SplitClip, apply_cut
from reelio_core.errors import EditConflict, InvalidEdit
from reelio_core.models import (
    ProjectSettings,
    Resolution,
    TextElement,
    TextStyle,
    Timeline,
)
from reelio_core.motion_models import MotionElement
from reelio_core.resources import heavy_work
from reelio_core.store import ProjectStore
from reelio_core.visual import COLOR_PRESETS, VISUAL_PRESETS, color_preset, parse_cube
from reelio_core.visual_models import (
    ColorControls,
    ColorPreset,
    ElementDepth,
    Grade,
    VisualEffect,
    VisualKeyframe,
    VisualMask,
    VisualSettings,
)
from reelio_render import ffmpeg as pipeline
from reelio_render.errors import RenderFailed
from reelio_render.ffmpeg import build_plan, render_mp4
from reelio_render.segmentation import prepare_mask, sample_png
from reelio_render.visual import add_effect
from reelio_render.visual_analysis import sample_visuals

IDENTITY = b"""TITLE "Identity"
LUT_3D_SIZE 2
0 0 0
1 0 0
0 1 0
1 1 0
0 0 1
1 0 1
0 1 1
1 1 1
"""


def test_visual_schema_and_lut_validation():
    assert "visual" not in Timeline.model_validate({"schema_version": 1}).model_dump()
    assert set(COLOR_PRESETS) == set(get_args(ColorPreset))
    assert len(VISUAL_PRESETS) == 7
    assert color_preset("teal-and-orange", 0) == ColorControls()
    assert color_preset("monochrome", 0.5).saturation == -0.5
    assert color_preset("silver-print", 0.5).saturation == -0.34
    with pytest.raises(ValidationError):
        ColorControls(saturation=2)
    with pytest.raises(ValidationError):
        VisualEffect(
            clip_id=uuid4(),
            kind="blur",
            start_us=10,
            end_us=20,
            keyframes=(VisualKeyframe(offset_us=11, intensity=0.4),),
        )
    with pytest.raises(ValidationError):
        VisualSettings(
            effects=(
                VisualEffect(
                    clip_id=uuid4(), kind="background-blur", start_us=0, end_us=30
                ),
            )
        )
    lut = parse_cube(IDENTITY)
    assert parse_cube(lut.serialize(0.3)).digest == lut.digest
    for bad in (
        b"",
        IDENTITY.replace(b"1 1 1", b"NaN 1 1"),
        IDENTITY[:-6],
        IDENTITY.replace(b"LUT_3D_SIZE", b"LUT_1D_SIZE"),
        IDENTITY * 2,
    ):
        with pytest.raises(InvalidEdit):
            parse_cube(bad)


@pytest.fixture
def project_video(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg is required.")
    path = tmp_path / "visual.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=red:s=320x180:r=24:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=f=440:r=48000:d=2",
            "-vf",
            "drawbox=x=95:y=0:w=130:h=180:color=blue:t=fill",
            "-c:v",
            "libx264",
            "-threads",
            "1",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
        timeout=15,
    )
    store = ProjectStore(tmp_path / "projects")
    project = store.create(
        "Visual", ProjectSettings(resolution=Resolution(width=320, height=180))
    )

    async def chunks():
        yield path.read_bytes()

    asset = asyncio.run(
        store.import_media(project.id, path.name, chunks(), initialize_timeline=True)
    )
    project = store.load(project.id)
    clip = project.timeline.tracks[0].clips[0]
    return store, project, asset, clip, ffmpeg


def project_with(project, **changes):
    return type(project).model_validate(
        {
            **dict(project),
            "timeline": Timeline.model_validate({**dict(project.timeline), **changes}),
        }
    )


def test_visual_mutations_are_revisioned_and_survive_split(project_video, monkeypatch):
    store, project, _asset, clip, _ffmpeg = project_video
    root = f"/api/projects/{project.id}/visual"
    monkeypatch.setitem(app.dependency_overrides, get_project_store, lambda: store)
    with TestClient(app, base_url="http://127.0.0.1") as api:
        revision = store.timeline_state(project.id).revision
        lut = api.post(root + "/luts", content=IDENTITY)
        assert lut.status_code == 201
        result = api.post(
            root + "/edits",
            json={
                "revision": revision,
                "edit": {
                    "operation": "lut",
                    "clip_id": str(clip.id),
                    "digest": lut.json()["digest"],
                },
            },
        )
        assert result.status_code == 200
        assert (
            api.post(
                root + "/edits",
                json={
                    "revision": revision,
                    "edit": {
                        "operation": "grade",
                        "preset": "cinematic",
                    },
                },
            ).status_code
            == 409
        )
        revision = result.json()["revision"]
        prefix = f"/api/projects/{project.id}"
        undo = api.post(prefix + "/timeline/undo", json={"revision": revision}).json()
        assert "visual" not in undo["timeline"]
        redo = api.post(
            prefix + "/timeline/redo", json={"revision": undo["revision"]}
        ).json()
        assert redo["timeline"]["visual"]["grades"][0]["lut"] == lut.json()["digest"]
        skill = api.post(
            prefix + "/skills/cinematic-intro",
            json={
                "revision": redo["revision"],
                "title": "Film",
                "visual": {},
            },
        )
        assert skill.status_code == 200, skill.text
    timeline = apply_cut(
        store.load(project.id), SplitClip(clip_id=clip.id, timeline_time_us=1_000_000)
    )
    assert len(timeline.visual.grades) == 2 and len(timeline.visual.effects) == 6
    assert len({item.id for item in timeline.visual.effects}) == 6


def test_color_analysis_mask_cache_and_missing_model(
    project_video, tmp_path, monkeypatch
):
    pytest.importorskip("numpy")
    store, project, asset, clip, ffmpeg = project_video
    path = store.media_path(project.id, asset.id)
    measured = sample_visuals(path, 0, 2_000_000, "eco")
    assert measured.samples == 8 and measured.channel_means[1] < 0.1
    with heavy_work:
        assert sample_visuals(path, 0, 2_000_000, "eco") is measured
    config = VisualMask(
        clip_id=clip.id,
        kind="rectangle",
        feather=0,
        region=Region(x=0.25, y=0.25, width=0.5, height=0.5),
    )
    mask = prepare_mask(
        config,
        asset,
        path,
        tmp_path,
        tmp_path / "mask-cache",
        0,
        2_000_000,
        "eco",
        ffmpeg,
    )
    assert not mask.cached and mask.frames == 1
    assert prepare_mask(
        config,
        asset,
        path,
        tmp_path,
        tmp_path / "mask-cache",
        0,
        2_000_000,
        "eco",
        ffmpeg,
    ).cached
    data = mask.path.read_bytes()
    assert data[0] == 0 and data[mask.height // 2 * mask.width + mask.width // 2] == 255
    assert sample_png(mask).startswith(b"\x89PNG")
    monkeypatch.setenv("REELIO_SEGMENTATION_MODEL", str(tmp_path / "missing.tflite"))
    with pytest.raises(RenderFailed, match="explicitly provision"):
        prepare_mask(
            config.model_copy(update={"kind": "person"}),
            asset,
            path,
            tmp_path,
            None,
            0,
            2_000_000,
            "eco",
            ffmpeg,
        )


def test_person_temporal_smoothing_and_fallback(project_video, tmp_path, monkeypatch):
    np = pytest.importorskip("numpy")
    store, project, asset, clip, ffmpeg = project_video
    source = store.media_path(project.id, asset.id)
    monkeypatch.setattr("reelio_render.segmentation.model_available", lambda: True)
    shape = (144, 256)
    data = [
        np.full(shape, 0.6),
        np.full(shape, 0.95),
        np.zeros(shape),
        np.zeros(shape),
        np.zeros(shape),
        np.full(shape, 0.85),
    ]

    def engine():
        frames = iter(data)
        return lambda _frame: next(frames)

    monkeypatch.setattr("reelio_render.segmentation._person_inference", engine)
    config = VisualMask(
        clip_id=clip.id,
        kind="person",
        feather=0,
        segmentation={"interval_us": 200_000, "smoothing": 0.5},
    )
    result = prepare_mask(
        config, asset, source, tmp_path, None, 0, 1_200_000, "eco", ffmpeg
    )
    pixels = np.frombuffer(result.path.read_bytes(), dtype=np.uint8).reshape(
        result.frames, -1
    )[:, 0]
    assert result.misses == 3
    assert pixels[0] < pixels[1] < 255
    assert pixels[1] == pixels[2] == pixels[3]
    assert pixels[4] == 255
    with pytest.raises(RenderFailed, match="confidence was too low"):
        error_options = config.segmentation.model_copy(update={"fallback": "error"})
        prepare_mask(
            config.model_copy(update={"segmentation": error_options}),
            asset,
            source,
            tmp_path,
            None,
            0,
            1_200_000,
            "eco",
            ffmpeg,
        )


def ffmpeg_capture(ffmpeg, *args):
    return subprocess.check_output([ffmpeg, "-v", "error", *map(str, args)], timeout=15)


def test_visual_effect_uses_exact_source_frame_window(project_video):
    _, _, _, clip, ffmpeg = project_video
    graph = ["[0:v]format=yuv420p[base]"]
    effect = VisualEffect(
        clip_id=clip.id,
        kind="desaturate",
        start_us=1_500_000,
        end_us=1_750_000,
        intensity=1,
    )
    add_effect(graph, "base", "out", effect, 32, 16, Fraction(4), 1_000_000, 2_000_000)
    raw = ffmpeg_capture(
        ffmpeg,
        "-filter_complex_threads",
        "1",
        "-f",
        "lavfi",
        "-i",
        "color=red:s=32x16:r=4:d=1",
        "-filter_complex",
        ";".join(graph),
        "-map",
        "[out]",
        "-c:v",
        "rawvideo",
        "-threads",
        "1",
        "-pix_fmt",
        "yuv420p",
        "-f",
        "rawvideo",
        "-",
    )
    assert [raw[i * 768 + 512] for i in range(4)] == [90, 90, 128, 90]


def test_render_depth_background_grade_camera_and_audio_alignment(
    project_video, tmp_path
):
    pytest.importorskip("numpy")
    store, project, asset, clip, ffmpeg = project_video
    source = store.media_path(project.id, asset.id)
    original = hashlib.sha256(source.read_bytes()).hexdigest()
    camera = CameraEffect(
        clip_id=clip.id,
        start_us=0,
        end_us=clip.source_end_us,
        keyframes=(CameraKeyframe(offset_us=clip.source_end_us, x=0.56, zoom=1.13),),
    )
    title = TextElement(
        text="DEPTH DEPTH DEPTH",
        start_us=200_000,
        end_us=1_700_000,
        style=TextStyle(font_size=155, y=55, outline=0, shadow=0),
    )
    mask = VisualMask(
        clip_id=clip.id,
        kind="rectangle",
        feather=0,
        background_color="#33AA55",
        region=Region(x=0.34, y=0.05, width=0.32, height=0.9),
    )
    visual = VisualSettings(
        grades=(Grade(controls=ColorControls(saturation=-0.1, exposure=0.15)),),
        effects=(
            VisualEffect(
                clip_id=clip.id,
                kind="vignette",
                start_us=0,
                end_us=clip.source_end_us,
                intensity=0.3,
                keyframes=(VisualKeyframe(offset_us=1_000_000, intensity=0.8),),
            ),
        ),
        masks=(mask,),
        behind=(ElementDepth(kind="text", element_id=title.id),),
    )
    output, baseline, foreground = (
        tmp_path / name for name in ("visual-out.mp4", "before.mp4", "front.mp4")
    )
    variants = (
        (output, {"camera": (camera,), "text": (title,), "visual": visual}),
        (baseline, {"camera": (camera,), "text": (title,)}),
        (
            foreground,
            {
                "camera": (camera,),
                "text": (title,),
                "visual": visual.model_copy(update={"behind": ()}),
            },
        ),
    )
    for path, changes in variants:
        render_mp4(
            build_plan(project_with(project, **changes)), lambda _: source, path, ffmpeg
        )
    samples = [
        ffmpeg_capture(ffmpeg, "-i", path, "-map", "0:a", "-f", "s16le", "-")
        for path in (output, baseline, foreground)
    ]
    assert samples[0] == samples[1] == samples[2]
    assert hashlib.sha256(source.read_bytes()).hexdigest() == original

    def frame(path: Path, at):
        return ffmpeg_capture(
            ffmpeg,
            "-ss",
            at,
            "-i",
            path,
            "-frames:v",
            "1",
            "-threads",
            "1",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "-",
        )

    depth, front = (frame(path, "0.85") for path in (output, foreground))
    near_center = [3 * (y * 320 + x) for y in range(64, 125) for x in range(120, 193)]
    assert any(min(front[i : i + 3]) > 215 for i in near_center)
    assert not any(min(depth[i : i + 3]) > 215 for i in near_center)
    assert depth[3 * 8 + 1] > depth[3 * 8]
    assert len(frame(output, "1.95")) == 320 * 180 * 3


def test_motion_depth_passes_share_one_worker_and_restore_subject_between_layers(
    project_video,
    tmp_path,
    monkeypatch,
):
    _, project, _, clip, ffmpeg = project_video
    back = MotionElement(kind="rectangle", start_us=0, end_us=1_000_000)
    front = MotionElement(kind="circle", start_us=0, end_us=1_000_000)
    visual = VisualSettings(
        masks=(VisualMask(clip_id=clip.id),),
        behind=(ElementDepth(kind="motion", element_id=back.id),),
    )
    plan = build_plan(project_with(project, motion=(back, front), visual=visual))
    calls = []

    def paired(front_layer, back_layer, *_args):
        calls.append((front_layer.elements, back_layer.elements))

    monkeypatch.setattr(pipeline, "_motion_assets", lambda *_: None)
    monkeypatch.setattr(pipeline, "render_depth_motion", paired)
    monkeypatch.setattr(
        pipeline, "render_motion", lambda *_: pytest.fail("Unexpected extra worker")
    )
    inputs, result, _, steps = pipeline._picture_options(
        plan,
        tmp_path,
        lambda _: tmp_path,
        ffmpeg,
        monotonic() + 1,
        lambda *_: None,
        tmp_path / "masks",
    )
    graph = ";".join(steps)
    assert calls == [((front,), (back,))]
    assert inputs.count("-i") == 3
    assert (
        graph.index("behindmotion0picture]")
        < graph.index("alphamerge")
        < graph.index("[motion0picture]")
    )
    assert result == "[motion0picture]"


def test_segmentation_uses_shared_slot_and_cancels(project_video, monkeypatch):
    store, project, _asset, clip, _ffmpeg = project_video
    jobs = SegmentationJobs()
    entered = Event()
    revision = store.timeline_state(project.id).revision
    request = SegmentRequest(revision=revision, mask=VisualMask(clip_id=clip.id))

    def running(*_args):
        from reelio_render.control import render_control

        entered.set()
        control = render_control.get()
        assert control.cancelled.wait(4)
        control.check()

    monkeypatch.setattr("reelio_api.visual.prepare_mask", running)
    with heavy_work, pytest.raises(EditConflict):
        jobs.start(store, project.id, request)
    job = jobs.start(store, project.id, request)
    assert entered.wait(4)
    jobs.cancel(project.id, job.id)
    deadline = monotonic() + 4
    while (
        jobs.get(project.id, job.id)[0].status != "cancelled" and monotonic() < deadline
    ):
        sleep(0.02)
    assert jobs.get(project.id, job.id)[0].status == "cancelled"
    jobs.shutdown()

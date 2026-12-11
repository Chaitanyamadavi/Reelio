import asyncio
import shutil
import subprocess
from datetime import UTC, datetime
from threading import Event
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from reelio_api.camera import BeatCamera, edit_camera
from reelio_api.main import app
from reelio_api.projects import get_project_store
from reelio_core.camera import audio_accents, frame_crop, output_resolution, pose_at
from reelio_core.camera_models import (
    CameraEffect,
    CameraKeyframe,
    Region,
    TrackingSettings,
    Transform,
)
from reelio_core.cut import (
    AddClip,
    DeleteClip,
    MoveClip,
    SplitClip,
    TrimClip,
    apply_cut,
)
from reelio_core.errors import EditConflict
from reelio_core.models import (
    Clip,
    MediaAsset,
    Project,
    ProjectSettings,
    Resolution,
    Timeline,
)
from reelio_core.probe import probe_media
from reelio_core.resources import heavy_work
from reelio_core.store import ProjectStore
from reelio_render.analysis import AudioAnalysis
from reelio_render.ffmpeg import build_plan, render_mp4
from reelio_render.tracking import (
    Observation,
    TrackingJobs,
    TrackingRequest,
    TrackingStatus,
    associate,
    tracking_effect,
)


def picture():
    asset = MediaAsset(
        filename="sample.mp4",
        kind="video",
        duration_us=4_000_000,
        resolution=Resolution(width=320, height=180),
        has_audio=True,
    )
    now = datetime.now(UTC)
    project = Project(
        name="Camera test", assets=(asset,), created_at=now, updated_at=now
    )
    project = __replace(
        project, apply_cut(project, AddClip(asset_id=asset.id, source_start_us=500_000))
    )
    return project, asset, project.timeline.tracks[0].clips[0]


def __replace(project, timeline):
    return project.model_copy(update={"timeline": timeline})


def test_camera_schema_aspect_interpolation_and_safe_crop():
    _, _, clip = picture()
    assert "camera" not in Timeline.model_validate({"schema_version": 1}).model_dump()
    with pytest.raises(ValidationError, match="inside"):
        Region(x=0.8, width=0.3)
    with pytest.raises(ValidationError, match="ordered"):
        CameraEffect(
            clip_id=clip.id,
            start_us=0,
            end_us=200,
            keyframes=(CameraKeyframe(offset_us=200), CameraKeyframe(offset_us=150)),
        )
    effect = CameraEffect(
        clip_id=clip.id,
        start_us=500_000,
        end_us=1_500_000,
        keyframes=(CameraKeyframe(offset_us=1_000_000, x=0.9, zoom=2, rotation=10),),
    )
    mid = pose_at(effect, 1_000_000)
    assert (mid.x, mid.zoom, mid.rotation) == (0.7, 1.5, 5)
    assert pose_at(effect, 400_000) == Transform()
    source = Resolution(width=1920, height=1080)
    for aspect, dimensions in (
        ("16:9", (1920, 1080)),
        ("9:16", (1080, 1920)),
        ("1:1", (1080, 1080)),
        ("4:5", (1080, 1350)),
    ):
        size = output_resolution(source, aspect)
        assert (size.width, size.height) == dimensions
        x, y, width, height = frame_crop(
            source.width,
            source.height,
            size.width,
            size.height,
            effect,
            Transform(x=1, y=0, rotation=12, zoom=2),
        )
        assert (
            0 <= x < x + width <= source.width and 0 <= y < y + height <= source.height
        )
        assert width / height == pytest.approx(size.width / size.height)


def test_camera_source_clock_survives_cut_operations():
    project, _, clip = picture()
    effect = CameraEffect(
        clip_id=clip.id,
        start_us=500_000,
        end_us=4_000_000,
        keyframes=(CameraKeyframe(offset_us=3_500_000, zoom=2),),
    )
    project = __replace(
        project, project.timeline.model_copy(update={"camera": (effect,)})
    )
    project = __replace(
        project,
        apply_cut(
            project,
            TrimClip(clip_id=clip.id, source_start_us=900_000, source_end_us=3_500_000),
        ),
    )
    project = __replace(
        project,
        apply_cut(project, MoveClip(clip_id=clip.id, timeline_start_us=600_000)),
    )
    assert project.timeline.camera == (effect,)
    split = apply_cut(project, SplitClip(clip_id=clip.id, timeline_time_us=1_800_000))
    assert len(split.camera) == 2
    left, right = split.camera
    assert left.id != right.id and pose_at(left, 2_100_000) == pose_at(right, 2_100_000)
    deleted = apply_cut(__replace(project, split), DeleteClip(clip_id=clip.id))
    assert deleted.camera == (right,)


def test_tracking_confidence_loss_and_selection():
    project, asset, clip = picture()
    part = Region(x=0.15, y=0.24, width=0.13, height=0.28)
    group = {}
    associate(
        group,
        [
            Observation(time_us=500_000, box=part, confidence=0.9),
            Observation(
                time_us=500_000, box=part.model_copy(update={"x": 0.7}), confidence=0.8
            ),
        ],
        500_000,
    )
    associate(
        group,
        [
            Observation(
                time_us=1_000_000,
                box=part.model_copy(update={"x": 0.17}),
                confidence=0.1,
            )
        ],
        500_000,
    )
    associate(
        group,
        [
            Observation(
                time_us=2_500_000,
                box=part.model_copy(update={"x": 0.35}),
                confidence=0.85,
            )
        ],
        500_000,
    )
    assert len(group) == 2 and len(group[1]) == 3 and len(group[2]) == 1
    from uuid import uuid4

    job = TrackingStatus(
        id=uuid4(),
        asset_id=asset.id,
        start_us=clip.source_start_us,
        end_us=clip.source_end_us,
        interval_us=500_000,
        method="face",
        status="succeeded",
    )
    settings = TrackingSettings(analysis_id=job.id, subject_id=1, confidence=0.45)
    effect = tracking_effect(
        clip,
        asset,
        project.settings.resolution,
        job,
        tuple(group[1]),
        settings,
        zoom=1.2,
        safe_margin=0.1,
    )
    assert (
        effect.keyframes[0].x == effect.keyframes[1].x
    )  # The hold spans low-confidence samples.
    assert 0 < effect.keyframes[-1].x - effect.keyframes[-2].x < 0.16
    assert pose_at(effect, 3_600_000).x == effect.keyframes[-1].x


def test_spaced_audio_accents_use_source_time(monkeypatch, tmp_path):
    project, _, clip = picture()
    timestamps = [250_000, 750_000, 950_000, 2_000_000, 2_350_000, 3_950_000]
    direct = audio_accents(clip, timestamps, spacing_us=900_000, intensity=0.5)
    assert [point.offset_us for point in direct.keyframes if point.zoom > 1] == [
        340_000,
        1_590_000,
    ]
    path = tmp_path / "asset"
    path.touch()
    monkeypatch.setattr(
        "reelio_api.camera.analyze",
        lambda *_: AudioAnalysis(
            duration_us=4_000_000,
            beats_us=timestamps,
            peaks_us=[],
            transients_us=[],
            waveform=[],
            silence=[],
            activity=[],
        ),
    )
    edited = edit_camera(
        project,
        BeatCamera(operation="audio_sync", clip_id=clip.id, spacing_us=900_000),
        path,
    )
    assert len(edited.camera[0].keyframes) == 7


def media_video(path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg is required.")
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=red:size=320x180:r=30:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=330:sample_rate=48000:duration=2",
            "-vf",
            "drawbox=x=160:y=0:w=160:h=180:color=blue:t=fill",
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
    return ffmpeg


def test_render_portrait_pan_rotation_audio_and_boundaries(tmp_path, ffprobe):
    path = tmp_path / "source.mp4"
    ffmpeg = media_video(path)
    asset = probe_media(path, path.name, ffprobe)
    origin = path.read_bytes()
    now = datetime.now(UTC)
    clip = Clip(
        asset_id=asset.id,
        timeline_start_us=0,
        source_start_us=0,
        source_end_us=2_000_000,
    )
    from reelio_core.models import Track

    effect = CameraEffect(
        clip_id=clip.id,
        start_us=0,
        end_us=2_000_000,
        keyframes=(
            CameraKeyframe(offset_us=0, x=0.2, zoom=1.12, rotation=8),
            CameraKeyframe(offset_us=2_000_000, x=0.8, zoom=1.3, rotation=-8),
        ),
    )
    project = Project(
        name="Render",
        assets=(asset,),
        created_at=now,
        updated_at=now,
        settings=ProjectSettings(resolution=Resolution(width=320, height=180)),
        timeline=Timeline(
            tracks=(Track(name="Picture", clips=(clip,)),),
            camera=(effect,),
            output_aspect_ratio="9:16",
        ),
    )
    output = tmp_path / "mix.mp4"
    render_mp4(build_plan(project), lambda _: path, output, ffmpeg)
    result = probe_media(output, output.name, ffprobe)
    assert result.resolution == Resolution(width=180, height=320)
    assert result.duration_us == pytest.approx(2_000_000, abs=3000)
    assert (
        result.frame_rate.numerator == 30
        and result.video_codec == "h264"
        and result.audio_codec == "aac"
    )
    assert path.read_bytes() == origin

    def pixels(at):
        return subprocess.check_output(
            [
                ffmpeg,
                "-v",
                "error",
                "-ss",
                str(at),
                "-i",
                str(output),
                "-frames:v",
                "1",
                "-threads",
                "1",
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                "-",
            ],
            timeout=10,
        )

    for moment, colored_index in ((0.1, 0), (1.85, 2)):
        picture_data = pixels(moment)
        for index in (
            0,
            (180 - 1) * 3,
            180 * 319 * 3,
            (180 * 320 - 1) * 3,
            (180 * 160 + 90) * 3,
        ):
            assert picture_data[index + colored_index] > 150

    # A pan must still reposition a zoomed picture when source and canvas
    # have the same aspect ratio and the initial fill crop has no slack.
    output = tmp_path / "landscape.mp4"
    landscape = effect.model_copy(
        update={
            "keyframes": (
                CameraKeyframe(offset_us=0, x=0, zoom=1.7),
                CameraKeyframe(offset_us=2_000_000, x=1, zoom=1.7),
            )
        }
    )
    project = __replace(
        project,
        project.timeline.model_copy(
            update={"output_aspect_ratio": None, "camera": (landscape,)}
        ),
    )
    render_mp4(build_plan(project), lambda _: path, output, ffmpeg)
    center = (320 * 90 + 160) * 3
    assert pixels(0.1)[center] > 150
    assert pixels(1.85)[center + 2] > 150


def test_camera_revision_history_and_tracking_cancellation(
    tmp_path, monkeypatch, ffprobe
):
    path = tmp_path / "source.mp4"
    ffmpeg = media_video(path)
    store = ProjectStore(tmp_path / "projects")
    project = store.create("API camera", ProjectSettings())

    async def chunks():
        yield path.read_bytes()

    asset = asyncio.run(
        store.import_media(project.id, path.name, chunks(), initialize_timeline=True)
    )
    clip = store.load(project.id).timeline.tracks[0].clips[0]
    monkeypatch.setitem(app.dependency_overrides, get_project_store, lambda: store)
    root = f"/api/projects/{project.id}"
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post(
            root + "/camera/edits",
            json={
                "revision": 1,
                "edit": {
                    "operation": "reframe",
                    "clip_id": str(clip.id),
                    "aspect": "4:5",
                },
            },
        )
        assert response.status_code == 200
        assert response.json()["timeline"]["camera"]
        assert (
            client.post(
                root + "/camera/edits",
                json={"revision": 1, "edit": {"operation": "aspect", "aspect": "1:1"}},
            ).status_code
            == 409
        )
        assert (
            "camera"
            not in client.post(root + "/timeline/undo", json={"revision": 2}).json()[
                "timeline"
            ]
        )
        assert (
            client.post(root + "/timeline/redo", json={"revision": 3}).json()[
                "timeline"
            ]["output_aspect_ratio"]
            == "4:5"
        )
        skill = client.post(
            root + "/skills/cinematic-intro",
            json={"revision": 4, "title": "Camera", "camera": {}},
        )
        assert skill.status_code == 200 and skill.json()["revision"] == 5
        assert (
            len(client.get(root + "/timeline/state").json()["timeline"]["camera"]) == 1
        )
        logo = subprocess.check_output(
            [
                ffmpeg,
                "-v",
                "error",
                "-i",
                str(path),
                "-threads",
                "1",
                "-frames:v",
                "1",
                "-f",
                "image2pipe",
                "-c:v",
                "png",
                "-",
            ],
            timeout=10,
        )
        image = client.post(
            root + "/assets",
            params={"filename": "product.png"},
            headers={"content-type": "application/octet-stream"},
            content=logo,
        ).json()
        product = client.post(
            root + "/skills/product-showcase",
            json={
                "revision": 5,
                "title": "Product",
                "image_id": image["id"],
                "camera": {},
            },
        )
        assert product.status_code == 200 and product.json()["revision"] == 6
        timeline = client.get(root + "/timeline/state").json()["timeline"]
        product_plate = next(
            item
            for item in timeline["motion"]
            if item["properties"]["image_asset_id"] == image["id"]
        )
        assert product_plate["keyframes"][-1]["value"] > 1

    manager = TrackingJobs()
    started = Event()
    request = TrackingRequest(asset_id=asset.id)

    def interrupted(_asset, _path, _request, _end, _ffmpeg, control, _progress):
        started.set()
        assert control.cancelled.wait(5)
        control.check()

    monkeypatch.setattr("reelio_render.tracking.analyze_subjects", interrupted)
    with heavy_work, pytest.raises(EditConflict):
        manager.start(store, project.id, request)
    job = manager.start(store, project.id, request)
    assert started.wait(2)
    manager.cancel(project.id, job.id)
    limit = monotonic() + 4
    while manager.get(project.id, job.id).status != "cancelled" and monotonic() < limit:
        sleep(0.02)
    assert manager.get(project.id, job.id).status == "cancelled"
    monkeypatch.setattr("reelio_render.tracking.analyze_subjects", lambda *_: {})
    finished = manager.start(store, project.id, request)
    limit = monotonic() + 4
    while (
        manager.get(project.id, finished.id).status != "succeeded"
        and monotonic() < limit
    ):
        sleep(0.02)
    assert manager.start(store, project.id, request).id == finished.id

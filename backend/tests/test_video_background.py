import json
import shutil
import subprocess
from datetime import UTC, datetime
from uuid import uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient

from reelio_api.main import app
from reelio_core.cut import SplitClip, TrimClip, apply_cut
from reelio_core.models import Clip, Project, Resolution, Timeline, Track
from reelio_core.probe import probe_media
from reelio_core.visual_models import (
    ColorControls,
    Grade,
    VideoBackground,
    VisualSettings,
)
from reelio_render.ffmpeg import build_plan, render_mp4


def recording(path, size="320x180", frames=36):
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg required")
    # White registration bars at both edges detect accidental foreground crops.
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=red:s={size}:r=24000/1001",
            "-f",
            "lavfi",
            "-i",
            "sine=f=490:r=48000:d=1.51",
            "-vf",
            "drawbox=c=blue:t=fill:enable='gte(n,18)',drawbox=x=0:y=0:w=iw/10:h=ih:c=white:t=fill,drawbox=x=iw*0.9:y=0:w=iw/10:h=ih:c=white:t=fill",
            "-frames:v",
            str(frames),
            "-c:v",
            "libx264",
            "-threads",
            "1",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
        timeout=20,
    )
    return probe_media(path, path.name, "ffprobe")


def project_for(assets, bg):
    now = datetime.now(UTC)
    clip = Clip(
        asset_id=assets[0].id,
        source_start_us=0,
        source_end_us=1_500_000,
        timeline_start_us=0,
    )
    return Project(
        name="Portrait",
        created_at=now,
        updated_at=now,
        assets=assets,
        timeline=Timeline(background=bg, tracks=[Track(name="Source", clips=[clip])]),
    )


def frames(path):
    data = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            path,
            "-vf",
            "scale=90:160:flags=area",
            "-pix_fmt",
            "bgr24",
            "-f",
            "rawvideo",
            "-",
        ],
        timeout=20,
    )
    return np.frombuffer(data, dtype=np.uint8).reshape(-1, 160, 90, 3)


@pytest.mark.parametrize("width", [720, 1080])
def test_native_clock_single_audio_and_full_width_after_trim_split(
    tmp_path, ffprobe, width
):
    source = tmp_path / "input.mp4"
    asset = recording(source)
    bg = VideoBackground(width=width)
    project = project_for([asset], bg)
    clip = project.timeline.tracks[0].clips[0]
    for edit in [
        TrimClip(clip_id=clip.id, source_start_us=250250, source_end_us=1251250),
        SplitClip(clip_id=clip.id, timeline_time_us=500500),
    ]:
        project = project.model_copy(update={"timeline": apply_cut(project, edit)})
        assert project.timeline.background == bg
    target = tmp_path / "output.mp4"
    render_mp4(build_plan(project), lambda _: source, target)
    streams = json.loads(
        subprocess.check_output(
            [ffprobe, "-v", "error", "-show_streams", "-of", "json", target]
        )
    )["streams"]
    assert sorted(s["codec_type"] for s in streams) == ["audio", "video"]
    video = next(s for s in streams if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == (width, width * 16 // 9)
    assert video["r_frame_rate"] == "24000/1001"
    assert all(abs(float(s["duration"]) - 1.001) < 0.042 for s in streams)
    images = frames(target)
    assert len(images) == 24
    assert images[:, 80, [2, -3], :].min() > 220
    for y in (12, 80, 145):
        assert images[:12, y, 45, 2].min() > 220
        assert images[12:, y, 45, 0].min() > 220

    def rms(path):
        samples = subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-ss",
                "0.1",
                "-i",
                path,
                "-t",
                "0.3",
                "-ac",
                "1",
                "-f",
                "f32le",
                "-",
            ]
        )
        return np.sqrt(np.mean(np.frombuffer(samples, dtype="f") ** 2))

    assert rms(target) == pytest.approx(rms(source), rel=0.08)


@pytest.mark.parametrize(
    "mode,size",
    [
        ("mirror", "180x320"),
        ("gradient", "240x240"),
        ("image", "320x180"),
        ("solid", "320x180"),
        ("video", "320x180"),
        ("fill", "320x180"),
    ],
)
def test_background_modes(tmp_path, mode, size, ffprobe):
    source = tmp_path / "main.mp4"
    assets = [recording(source, size)]
    paths = {assets[0].id: source}
    if mode in ("image", "video"):
        path = tmp_path / ("custom.mp4" if mode == "video" else "photo.png")
        if mode == "video":
            recording(path, frames=8)
        else:
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=0x00ff00:s=32x64",
                    "-frames:v",
                    "1",
                    str(path),
                ],
                check=True,
                timeout=10,
            )
        assets.append(probe_media(path, path.name, ffprobe))
        paths[assets[-1].id] = path
    bg = VideoBackground(
        mode=mode,
        asset_id=assets[1].id if len(assets) > 1 else None,
        scale=0.8,
        color="#00FF00",
        color_end="#0000FF",
        radius=0.05,
        shadow=0.5,
        border=0.015,
    )
    project = project_for(assets, bg)
    target = tmp_path / "output.mp4"
    render_mp4(
        build_plan(project, resolution=Resolution(width=180, height=320)),
        paths.get,
        target,
    )
    info = json.loads(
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
                target,
            ]
        )
    )["streams"][0]
    assert info["r_frame_rate"] == info["avg_frame_rate"] == "24000/1001"
    result = frames(target)
    assert len(result) == 36
    assert result[0, 80, 45, 2] > 220 and result[-1, 80, 45, 0] > 220
    if mode in ("solid", "gradient", "image"):
        assert result[:, 4, 45, 1].min() > 210
    if mode == "gradient":
        assert result[:, 156, 45, 0].min() > 220
    if mode == "video":
        assert result[:, 4, 45, 2].min() > 220
    if mode in ("mirror", "fill"):
        assert result[0, 4, 45, 2] > 220 and result[-1, 4, 45, 0] > 220


def test_custom_video_keeps_timeline_clock_across_cut_with_grade(tmp_path, ffprobe):
    source = tmp_path / "source.mp4"
    background = tmp_path / "loop.mp4"
    assets = [recording(source), recording(background, frames=24)]
    bg = VideoBackground(mode="video", asset_id=assets[1].id, blur=0)
    project = project_for(assets, bg)
    clip = project.timeline.tracks[0].clips[0]
    timeline = apply_cut(project, SplitClip(clip_id=clip.id, timeline_time_us=500500))
    grade = Grade(controls=ColorControls(contrast=0.05))
    timeline = timeline.model_copy(update={"visual": VisualSettings(grades=[grade])})
    project = project.model_copy(update={"timeline": timeline})
    target = tmp_path / "graded.mp4"
    render_mp4(
        build_plan(project, resolution=Resolution(width=180, height=320)),
        {assets[0].id: source, assets[1].id: background}.__getitem__,
        target,
    )
    images = frames(target)
    assert images[16, 8, 45, 2] > 200
    assert images[20, 8, 45, 0] > 200
    assert images[28, 8, 45, 2] > 200 and images[28, 80, 45, 0] > 200


def test_edits_validate_media_and_round_trip_history():
    with TestClient(app, base_url="http://127.0.0.1") as api:
        identifier = api.post("/api/projects", json={"name": "Background test"}).json()[
            "id"
        ]
        root = f"/api/projects/{identifier}"

        def edit(revision, **kwargs):
            return api.post(
                root + "/visual/edits",
                json={
                    "revision": revision,
                    "edit": {"operation": "video_background", **kwargs},
                },
            )

        assert (
            edit(0, preset="podcast-shorts").json()["timeline"]["background"][
                "foreground_y"
            ]
            == 0.33
        )
        assert edit(0, remove=True).status_code == 409
        assert edit(1, settings={"mode": "video", "asset_id": str(uuid4())}).is_error
        assert edit(1, settings={"blur": 101}).status_code == 422
        changed = edit(1, settings={"blur": 9}).json()["timeline"]["background"]
        assert changed["blur"] == 9 and changed["foreground_y"] == 0.33
        assert (
            api.post(root + "/timeline/undo", json={"revision": 2}).json()["timeline"][
                "background"
            ]["blur"]
            == 75
        )
        assert (
            api.post(root + "/timeline/redo", json={"revision": 3}).json()["timeline"][
                "background"
            ]
            == changed
        )
        assert not edit(4, remove=True).json()["timeline"].get("background")

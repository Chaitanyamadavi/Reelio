"""Exercise upright source geometry, render clocks and saved overrides."""

import json
import subprocess

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_video_background import project_for, recording

from reelio_api.main import app
from reelio_core.camera_models import Canvas, FramingOverride
from reelio_core.canvas import CanvasChange, canvas_edit, canvas_size
from reelio_core.cut import SplitClip, apply_cut
from reelio_core.probe import probe_media
from reelio_core.visual_models import VideoBackground
from reelio_render.ffmpeg import build_plan, render_mp4


@pytest.mark.parametrize(
    "aspect,edge,w,h",
    [
        ("original", None, 320, 180),
        ("9:16", 720, 720, 1280),
        ("9:16", 1080, 1080, 1920),
        ("16:9", 720, 1280, 720),
        ("16:9", 1080, 1920, 1080),
        ("1:1", 1080, 1080, 1080),
        ("4:5", 1080, 1080, 1350),
        ("2:3", 1080, 1080, 1620),
        ("3:2", 720, 1080, 720),
        ("4:3", 720, 960, 720),
        ("21:9", 720, 1680, 720),
        ("custom", None, 500, 302),
    ],
)
def test_upright_canvas_exports(tmp_path, ffprobe, aspect, edge, w, h):
    source = tmp_path / "input.mp4"
    asset = recording(source)
    p = project_for([asset], None)
    canvas = Canvas(
        aspect=aspect,
        edge=edge,
        **({"width": w, "height": h} if aspect == "custom" else {}),
    )
    t = canvas_edit(p, CanvasChange(canvas=canvas))
    assert t.tracks == p.timeline.tracks
    p = p.model_copy(update={"timeline": t})
    target = tmp_path / "output.mp4"
    render_mp4(build_plan(p), lambda _: source, target)
    streams = json.loads(
        subprocess.check_output(
            [ffprobe, "-v", "error", "-show_streams", "-of", "json", target]
        )
    )["streams"]
    video = next(s for s in streams if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == (w, h)
    assert video["r_frame_rate"] == "24000/1001"
    assert len(streams) == 2 and all(
        abs(float(s["duration"]) - 1.5) < 0.05 for s in streams
    )
    assert p.assets[0].resolution == asset.resolution


@pytest.mark.parametrize("mode", ["fit", "fill", "manual", "stretch", "smart"])
def test_framing_pixels_and_clip_split(tmp_path, ffprobe, mode):
    path = tmp_path / "source.mp4"
    p = project_for([recording(path)], VideoBackground(mode="solid", color="#00ff00"))
    clip = p.timeline.tracks[0].clips[0]
    frame = FramingOverride(mode=mode, x=0.25, y=0.125, scale=0.5)
    canvas = Canvas(aspect="custom", width=320, height=320)
    p = p.model_copy(update={"timeline": canvas_edit(p, CanvasChange(canvas=canvas))})
    p = p.model_copy(
        update={
            "timeline": canvas_edit(p, CanvasChange(clip_id=clip.id, framing=frame))
        }
    )
    t = apply_cut(p, SplitClip(clip_id=clip.id, timeline_time_us=750000))
    assert all(c.framing == frame for c in t.tracks[0].clips)
    out = tmp_path / "square.mp4"
    render_mp4(build_plan(p.model_copy(update={"timeline": t})), lambda _: path, out)
    frame = np.frombuffer(
        subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                out,
                "-frames:v",
                "1",
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                "-",
            ]
        ),
        dtype=np.uint8,
    ).reshape(320, 320, 3)
    if mode == "manual":
        assert frame[200, 240, 0] > 220 and frame[200, 100, 1] > 220
        assert frame[200, 165].min() > 210
    elif mode == "fit":
        assert frame[20, 160, 1] > 220 and frame[160, 6].min() > 210
    elif mode == "stretch":
        assert frame[20, 6].min() > 210
    else:
        assert frame[20, 6, 0] > 210 and frame[20, 6, 1] < 40


def test_rotation_and_dimension_guards(tmp_path, ffprobe):
    source = tmp_path / "original.mp4"
    recording(source)
    rotated = tmp_path / "rotated.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-display_rotation",
            "90",
            "-i",
            source,
            "-c",
            "copy",
            rotated,
        ],
        check=True,
    )
    p = project_for([probe_media(rotated, rotated.name, ffprobe)], None)
    assert canvas_size(p, Canvas()).width == 180
    for width, height in [(801, 600), (0, 720), (3840, 3840), (5000, 500)]:
        with pytest.raises(ValidationError):
            Canvas(aspect="custom", width=width, height=height)


def test_canvas_history_and_tracking(tmp_path, ffprobe):
    with TestClient(app, base_url="http://127.0.0.1") as api:
        project = api.post("/api/projects", json={"name": "Framing"}).json()["id"]
        root = "/api/projects/" + project
        video = tmp_path / "movie.mp4"
        recording(video)
        api.post(
            root + "/assets?filename=test.mp4&initialize_timeline=true",
            headers={"Content-Type": "application/octet-stream"},
            content=video.read_bytes(),
        ).raise_for_status()

        def change(revision, **values):
            return api.post(
                root + "/camera/edits",
                json={
                    "revision": revision,
                    "edit": {"operation": "canvas", "change": values},
                },
            )

        old = api.get(root + "/timeline/state").json()
        initial = old["revision"]
        changed = (
            change(
                initial,
                canvas={"aspect": "4:5", "edge": 720, "framing": {"mode": "smart"}},
            )
            .raise_for_status()
            .json()
        )
        assert (
            changed["timeline"]["tracks"][0]["clips"][0]["subject_path"]["keyframes"]
            is not None
        )
        assert change(initial, reset=True).status_code == 409
        undo = (
            api.post(root + "/timeline/undo", json={"revision": initial + 1})
            .raise_for_status()
            .json()
        )
        assert undo["timeline"] == old["timeline"]
        api.post(
            root + "/timeline/redo", json={"revision": initial + 2}
        ).raise_for_status()
        assert (
            api.get(root + "/timeline/state").json()["timeline"] == changed["timeline"]
        )

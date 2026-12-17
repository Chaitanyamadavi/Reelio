import subprocess
from fractions import Fraction
from uuid import uuid4

import numpy as np
import pytest

from reelio_clipping.analysis import _speaker
from reelio_clipping.candidates import Source
from reelio_clipping.highlights import rank_shorts
from reelio_clipping.models import CandidateRequest, Signal, Style
from reelio_clipping.production import _camera
from reelio_core.camera_models import CameraEffect
from reelio_core.models import Clip, MediaAsset
from reelio_render.camera import camera_filters

SECOND = 1_000_000


@pytest.mark.parametrize("width,height", [(360, 640), (640, 360)])
def test_split_framing_keeps_both_sides(width, height):
    effect = CameraEffect(clip_id=uuid4(), start_us=0, end_us=SECOND, framing="split")
    filters = camera_filters(effect, width, height, Fraction(30), 0, 16 / 9)
    raw = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-filter_threads",
            "1",
            "-f",
            "lavfi",
            "-i",
            "color=red:s=640x360:d=1,drawbox=x=320:w=320:h=360:c=lime:t=fill",
            "-vf",
            filters,
            "-frames:v",
            "1",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    frame = np.frombuffer(raw, np.uint8).reshape(height, width, 3)
    assert frame[height // 4, width // 4, 0] > 220
    assert frame[3 * height // 4, 3 * width // 4, 1] > 220


def test_shot_cut_and_speaker_motion():
    class Faces:
        def detectMultiScale(self, *args, **kwargs):
            return [(0, 0, 20, 20), (40, 0, 20, 20)]

    frames = np.zeros((4, 30, 60), np.uint8)
    frames[1, 12:18, 45:55] = 255
    assert _speaker(frames, Faces(), False) is None
    assert _speaker(frames, Faces(), True)[0] > 0.8
    clip = Clip(
        asset_id=uuid4(),
        source_start_us=0,
        source_end_us=5 * SECOND,
        timeline_start_us=0,
    )
    samples = [
        Signal(
            start_us=t * SECOND,
            end_us=(t + 1) * SECOND,
            cuts=int(t == 2),
            action_x=x,
            action_y=0.5,
        )
        for t, x in enumerate([0.2, 0.2, 0.8, 0.8])
    ]
    camera = _camera(clip, Style(name="Test", camera="action"), samples)
    assert [(k.offset_us, k.x) for k in camera.keyframes[1:3]] == [
        (2 * SECOND - 1, 0.2),
        (2 * SECOND, 0.8),
    ]


def test_replayed_action_is_shown_once():
    asset = MediaAsset(filename="replay.mp4", kind="video", duration_us=60 * SECOND)
    samples = [
        Signal(
            start_us=i * SECOND,
            end_us=(i + 1) * SECOND,
            visual=0.25 if 5 <= i % 30 < 14 else 0,
            signature=f"{(i % 30) * 0x100101010101010:016x}",
        )
        for i in range(60)
    ]
    source = Source(asset, signals=samples, regions=[(0, asset.duration_us)])
    picks, _, _ = rank_shorts(source, CandidateRequest(revision=0), uuid4(), "auto")
    assert len(picks) == 1
    assert all(
        picks[0].components[name] > 0 for name in ("opening", "action", "payoff")
    )


@pytest.mark.parametrize("x,expected_channel", [(0.15, 0), (0.85, 1)])
def test_manual_crop_matches_at_preview_and_export_sizes(x, expected_channel):
    from datetime import UTC, datetime

    from reelio_core.camera import apply_layout
    from reelio_core.camera_models import OutputLayout
    from reelio_core.models import (
        Project,
        ProjectSettings,
        Resolution,
        TextElement,
        Timeline,
        Track,
    )
    from reelio_render.ffmpeg import build_plan

    asset = MediaAsset(
        filename="edges.mp4",
        kind="video",
        duration_us=3 * SECOND,
        resolution=Resolution(width=640, height=360),
    )
    clip = Clip(
        asset_id=asset.id,
        source_start_us=SECOND,
        source_end_us=2 * SECOND,
        timeline_start_us=0,
    )
    cue = TextElement(
        asset_id=asset.id, text="shared", start_us=SECOND, end_us=2 * SECOND
    )
    now = datetime.now(UTC)
    draft = Project(
        name="Edges",
        created_at=now,
        updated_at=now,
        settings=ProjectSettings(resolution=Resolution(width=720, height=1280)),
        assets=(asset,),
        timeline=Timeline(tracks=(Track(name="Primary", clips=(clip,)),), text=(cue,)),
    )
    vertical = apply_layout(
        draft, "9:16", OutputLayout(framing="fill", x=x, caption_y=64)
    )
    horizontal = apply_layout(draft, "16:9", OutputLayout(framing="fit", caption_y=85))
    wide = build_plan(horizontal)
    assert wide.segments[0].camera is None and wide.text[0].style.y == 85
    for size in (Resolution(width=360, height=640), Resolution(width=720, height=1280)):
        plan = build_plan(vertical, resolution=size)
        assert plan.text[0].style.y == 64 and plan.text[0].text == wide.text[0].text
        assert (
            plan.segments[0].source_start_us
            == wide.segments[0].source_start_us
            == SECOND
        )
        framing = camera_filters(
            plan.segments[0].camera, size.width, size.height, plan.rate, SECOND, 16 / 9
        )
        raw = subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-filter_threads",
                "1",
                "-f",
                "lavfi",
                "-i",
                "color=red:s=640x360:d=1,drawbox=x=320:w=320:h=360:c=lime:t=fill",
                "-vf",
                framing + ",scale=16:16",
                "-frames:v",
                "1",
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                "-",
            ]
        )
        assert (
            np.frombuffer(raw, np.uint8).reshape(-1, 3)[:, expected_channel].min() > 220
        )

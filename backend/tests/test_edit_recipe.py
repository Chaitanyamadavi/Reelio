"""Regression tests for the deterministic editing layer, including a real render."""

import json
import subprocess
from functools import partial

import pytest
from pydantic import ValidationError

from reelio_clipping.advanced import rhythm_cuts, shot_boundaries
from reelio_clipping.analysis import store_input
from reelio_clipping.models import Signal, TranscriptInput
from reelio_clipping.production import whole_video
from reelio_clipping.repository import Repository
from reelio_clipping.templates import FullVideo, Look, restyle
from reelio_core.models import ProjectSettings, Resolution
from reelio_core.recipe import EditRecipe
from reelio_core.store import ProjectStore
from reelio_render.ffmpeg import build_plan, render_mp4


@pytest.mark.parametrize(
    "bad",
    [
        {"schema_version": 2},
        {"schema_version": True},
        {"intensity": "unknown"},
        {"zoom": 999},
        {"beat_sync": "yes"},
        {"speed": 2},
        {"command": "false"},
    ],
)
def test_recipe_rejects_invalid_versions_and_parameters(bad):
    with pytest.raises(ValidationError):
        EditRecipe.model_validate(bad)


def test_preset_resolution_and_looped_beats():
    presets = [
        EditRecipe(intensity=k).resolve()
        for k in ("minimal", "balanced", "aggressive", "cinematic")
    ]
    assert presets[0].zoom < presets[1].zoom < presets[2].zoom
    assert presets[-1].stabilize and presets[-1].grade == "cinematic"
    assert (
        EditRecipe(intensity="cinematic", stabilize=False).resolve().stabilize is False
    )
    motion = [
        Signal(start_us=i * 1_000_000, end_us=(i + 1) * 1_000_000, cuts=1)
        for i in range(7)
    ]
    assert shot_boundaries(0, 7_000_000, motion, presets[-1]) == [3_000_000]
    beats = [0, 500_000, 1_000_000, 1_500_000]
    assert rhythm_cuts(10_000_000, 16_000_000, 0, beats, [], presets[2], 2_000_000) == [
        12_000_000,
        14_000_000,
    ]
    assert not rhythm_cuts(0, 10_000_000, 0, beats[:2], [], presets[2])


@pytest.fixture
def recording(tmp_path, ffprobe):
    video, music = tmp_path / "source.mp4", tmp_path / "beats.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:duration=6:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=620:duration=6",
            "-threads",
            "1",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            video,
        ],
        check=True,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            r"aevalsrc=0.55*sin(2*PI*250*t)*lt(mod(t\,0.5)\,0.06):s=48000:d=6",
            music,
        ],
        check=True,
    )
    store = ProjectStore(tmp_path / "projects", ffprobe)
    parent = store.create("Reaction", ProjectSettings())
    asset, bed = store.import_generated(parent.id, [video, music], lambda: None)
    repo = Repository(store, parent.id)
    store_input(
        repo,
        asset,
        TranscriptInput(
            asset_id=asset.id,
            cues=[{"text": "Watch this", "start_us": 2_000_000, "end_us": 4_000_000}],
        ),
    )

    def create(transitions):
        request = FullVideo(
            asset_id=asset.id,
            plan={
                "revision": 0,
                "template_id": "classic-blur",
                "recipe": {
                    "intensity": "aggressive",
                    "grade": "cinematic",
                    "stabilize": True,
                    "music_id": bed.id,
                    "transitions": transitions,
                },
            },
        )
        result = whole_video(store, repo, request)
        return result.items[0].short

    return store, create


def test_recipe_preserves_speech_and_is_undoable(recording):
    store, create = recording
    short = create("context")
    saved = store.load(short.project_id).timeline
    assert short.beat_cuts_us == (2_000_000, 4_000_000)
    assert saved.text[0].style.animation == "slide"
    assert saved.audio.ducking and {t.role for t in saved.audio.tracks} == {
        "music",
        "effects",
    }
    assert saved.visual.grades and saved.background.mode == "blur"
    assert len(saved.transitions) == 2
    assert saved.transitions[0].kind == "crossfade"
    assert saved.production.ramps
    assert all(not 2_000_000 <= r.center_us < 4_000_000 for r in saved.production.ramps)
    assert create("context").project_id == short.project_id
    undo = store.edit_timeline(short.project_id, short.revision, "undo")
    assert undo.timeline.production is None
    (clip,) = undo.timeline.tracks[0].clips
    assert (clip.source_start_us, clip.source_end_us) == (0, 6_000_000)
    assert (
        store.edit_timeline(short.project_id, undo.revision, "redo").timeline == saved
    )


def test_recipe_render_clock_and_audio(recording, tmp_path):
    store, create = recording
    short = create("off")
    project = store.load(short.project_id)
    plan = build_plan(project, resolution=Resolution(width=180, height=320))
    assert any(s.ramp for s in plan.segments)
    out = tmp_path / "edited.mp4"
    render_mp4(plan, partial(store.media_path, project.id), out)
    streams = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-of", "json", "-show_streams", out]
        )
    )["streams"]
    assert sorted(s["codec_type"] for s in streams) == ["audio", "video"]
    video = next(s for s in streams if s["codec_type"] == "video")
    assert (
        video["width"],
        video["height"],
        video["r_frame_rate"],
        int(video["nb_frames"]),
    ) == (180, 320, "24/1", 144)
    assert all(abs(float(s["duration"]) - 6) < 0.05 for s in streams)


def test_scene_fallback_and_recipe_replacement(recording):
    store, create = recording
    short = create("context")
    project = store.load(short.project_id)
    source = project.model_copy(update={"timeline": project.timeline.source_cut()})
    signals = [
        Signal(start_us=t, end_us=t + 500_000, cuts=1, action_x=0.75, action_y=0.4)
        for t in (200_000, 2_000_000, 2_200_000, 4_000_000, 5_900_000)
    ]
    timeline = restyle(
        source,
        Look(recipe=EditRecipe(beat_sync=False, background="fill")),
        signals=signals,
    )
    assert [c.source_start_us for c in timeline.tracks[0].clips] == [
        0,
        2_000_000,
        4_000_000,
    ]
    assert all(c.transform.x == 0.75 for c in timeline.camera)
    assert [t.kind for t in timeline.transitions] == ["wipe", "wipe"]
    assert not timeline.production.beat_cuts_us
    assert timeline.background.mode == "fill"
    crop = restyle(source, Look(recipe=EditRecipe(background="crop")), signals=signals)
    plan = build_plan(source.model_copy(update={"timeline": crop}))
    assert all(segment.camera.transform.x == 0.75 for segment in plan.segments)
    new = restyle(
        project, Look(recipe=EditRecipe(intensity="minimal", background="crop"))
    )
    assert new.tracks == project.timeline.tracks
    assert not new.audio.tracks and not new.audio.ducking
    assert not new.transitions and not new.production.ramps and not new.background


def test_colour_transition_on_the_exact_cut(recording, tmp_path, monkeypatch):
    store, create = recording
    project = store.load(create("fade_through_colour").project_id)
    plan = build_plan(project, resolution=Resolution(width=180, height=320))
    monkeypatch.setattr(
        "reelio_render.ffmpeg.render_motion",
        lambda *args: pytest.fail("Colour fades should stay in FFmpeg"),
    )
    output = tmp_path / "fades.mp4"
    render_mp4(plan, partial(store.media_path, project.id), output)
    pixels = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            output,
            "-vf",
            "scale=1:1,format=gray",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    assert len(pixels) == 144
    for cut in (48, 96):
        assert pixels[cut] < 5
        assert pixels[cut - 4] > 35 and pixels[cut + 4] > 35


@pytest.mark.parametrize("kind", ["scale", "crossfade", "wipe"])
def test_lightweight_transition_keeps_opposite_edges(tmp_path, kind):
    from time import monotonic

    import numpy as np

    from reelio_render.motion import MotionManifest, render_motion

    cv2 = pytest.importorskip("cv2")
    assets = tmp_path / "motion-assets"
    assets.mkdir()
    for name, value in [("out.png", 40), ("in.png", 200)]:
        assert cv2.imwrite(str(assets / name), np.full((32, 32, 3), value, np.uint8))
    manifest = MotionManifest(
        width=32,
        height=32,
        numerator=10,
        denominator=1,
        frames=4,
        windows=[dict(start=0, end=4)],
        elements=[],
        images={},
        transitions=[
            dict(
                kind=kind,
                direction="left",
                colour="#000000",
                start_us=0,
                cut_us=200_000,
                end_us=400_000,
                outgoing="out.png",
                incoming="in.png",
            )
        ],
    )
    render_motion(manifest, tmp_path, monotonic() + 5, lambda *_: None)

    def pixel(n, x):
        path = tmp_path / "motion-frames-0" / f"frame-{n:06d}.png"
        return tuple(cv2.imread(str(path), cv2.IMREAD_UNCHANGED)[16, x])

    if kind == "wipe":
        assert pixel(1, 3) == (200, 200, 200, 255) and pixel(1, 28)[3] == 0
        assert pixel(2, 28) == (40, 40, 40, 255) and pixel(2, 3)[3] == 0
    else:
        assert pixel(1, 16) == (200, 200, 200, 64)
        assert pixel(2, 16) == (40, 40, 40, 128)
        assert pixel(1, 0)[3] == (0 if kind == "scale" else 64)

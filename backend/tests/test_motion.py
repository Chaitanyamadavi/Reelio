import array
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import get_args

import pytest
from pydantic import ValidationError

from reelio_core.audio import AddAudio, SourceSettings, apply_audio
from reelio_core.audio_models import Enhancement
from reelio_core.camera import movement, replace_camera
from reelio_core.cut import MoveClip, apply_cut
from reelio_core.errors import EditConflict, InvalidEdit, UnsupportedExport
from reelio_core.models import (
    Clip,
    MediaAsset,
    Project,
    ProjectSettings,
    Resolution,
    TextElement,
    TextStyle,
    Timeline,
    Track,
)
from reelio_core.motion import (
    PRESETS,
    PresetName,
    add_motion,
    add_transition,
    delete_transition,
    make_preset,
)
from reelio_core.motion_models import (
    Animation,
    Keyframe,
    MotionElement,
    MotionProperties,
    Transform,
    Transition,
)
from reelio_core.probe import probe_media
from reelio_core.store import ProjectStore
from reelio_core.typography import add_text
from reelio_render import ffmpeg as pipeline
from reelio_render.ffmpeg import RenderFailed, build_plan, render_mp4

RENDERER_PACKAGE = (
    Path(__file__).resolve().parents[2] / "node_modules/@remotion/renderer/package.json"
)


def demo_project(first=None, second=None):
    now = datetime.now(UTC)
    first = first or MediaAsset(
        filename="left.mp4", kind="video", duration_us=2_000_000
    )
    second = second or MediaAsset(
        filename="right.mp4", kind="video", duration_us=2_000_000
    )
    return Project(
        name="Motion",
        assets=(first, second),
        created_at=now,
        updated_at=now,
        settings=ProjectSettings(resolution=Resolution(width=320, height=180)),
        timeline=Timeline(
            tracks=(
                Track(
                    name="Primary",
                    clips=(
                        Clip(
                            asset_id=first.id,
                            source_start_us=0,
                            source_end_us=1_000_000,
                            timeline_start_us=0,
                        ),
                        Clip(
                            asset_id=second.id,
                            source_start_us=0,
                            source_end_us=1_000_000,
                            timeline_start_us=1_000_000,
                        ),
                    ),
                ),
            )
        ),
    )


def replace(project, timeline):
    return Project.model_validate({**dict(project), "timeline": timeline})


def transition_for(project, **options):
    left, right = project.timeline.tracks[0].clips
    return Transition(
        from_clip_id=left.id, to_clip_id=right.id, **{"duration_us": 500_000, **options}
    )


def test_schemas_preserve_old_timeline_and_reject_invalid_motion_data():
    assert Timeline.model_validate_json('{"tracks":[]}').model_dump() == {
        "schema_version": 1,
        "tracks": (),
    }
    element = {"kind": "rectangle", "start_us": 0, "end_us": 10_000}
    for change in (
        {"start_us": 0.0},
        {"end_us": 0},
        {"kind": "javascript"},
        {"properties": {"background": "url(javascript:example)"}},
        {"transform": {"opacity": 1.01}},
        {"transform": {"anchor_x": -1}},
        {"keyframes": [{"property": "opacity", "offset_us": 0, "value": 2}]},
        {"keyframes": [{"property": "x", "offset_us": 10_001, "value": 1}]},
        {"animations": [{"kind": "spring", "duration_us": 10_000, "delay_us": 1}]},
    ):
        with pytest.raises(ValidationError):
            MotionElement.model_validate({**element, **change})
    duplicate = Keyframe(property="rotation", offset_us=5000, value=20)
    with pytest.raises(ValidationError, match="duplicate"):
        MotionElement(**element, keyframes=(duplicate, duplicate))
    with pytest.raises(ValidationError, match="image"):
        MotionElement(kind="image_overlay", start_us=0, end_us=1_000_000)


def test_presets_are_parameterized_and_motion_shares_the_undo_history(tmp_path):
    store = ProjectStore(tmp_path)
    project = store.create("Motion history", ProjectSettings())
    assert set(PRESETS) == set(get_args(PresetName))
    first = make_preset(
        "cinematic_title",
        100_000,
        900_000,
        text="A custom title",
        animation_duration_us=123_000,
    )
    assert first.properties.text == "A custom title"
    assert first.animations[0].duration_us == 123_000
    added = store.edit_timeline(
        project.id, 0, lambda snapshot: add_motion(snapshot, first)
    )
    with pytest.raises(EditConflict, match="changed"):
        store.edit_timeline(project.id, 0, "undo")
    caption = TextElement(text="Caption", start_us=100_000, end_us=900_000)
    store.edit_timeline(
        project.id, added.revision, lambda snapshot: add_text(snapshot, caption)
    )
    reopened = ProjectStore(tmp_path)
    undone = reopened.edit_timeline(project.id, 2, "undo")
    assert undone.timeline.text == () and undone.timeline.motion == (first,)
    removed = reopened.edit_timeline(project.id, 3, "undo")
    assert removed.timeline.motion == ()
    redone = reopened.edit_timeline(project.id, 4, "redo")
    assert redone.timeline.motion[0] == first
    assert '"motion"' in (tmp_path / str(project.id) / "project.json").read_text()


def test_boundaries_are_fixed_and_invalidating_cut_is_rejected():
    project = demo_project()
    transition = transition_for(project)
    timeline = add_transition(project, transition)
    assert timeline.transition_windows()[transition.id] == (
        750_000,
        1_000_000,
        1_250_000,
    )
    with pytest.raises(InvalidEdit, match="both sides"):
        add_transition(project, transition_for(project, duration_us=2_000_002))
    project = replace(project, timeline)
    with pytest.raises(InvalidEdit, match="overlap"):
        add_transition(project, transition_for(project, kind="wipe"))
    with pytest.raises(InvalidEdit, match="touching"):
        apply_cut(
            project,
            MoveClip(clip_id=transition.to_clip_id, timeline_start_us=1_100_000),
        )
    without = replace(project, delete_transition(project, transition.id))
    moved = apply_cut(
        without, MoveClip(clip_id=transition.to_clip_id, timeline_start_us=1_100_000)
    )
    assert moved.tracks[0].clips[1].timeline_start_us == 1_100_000


def test_motion_renders_only_active_frame_windows_and_rejects_subframe_transitions():
    project = demo_project()
    first = make_preset("cinematic_title", 100_000, 300_000)
    second = MotionElement(kind="circle", start_us=900_000, end_us=1_200_000)
    timeline = add_motion(replace(project, add_motion(project, first)), second)
    plan = build_plan(replace(project, timeline))
    assert [(item.start, item.end) for item in plan.motion.windows] == [
        (3, 9),
        (27, 36),
    ]
    small = transition_for(project, duration_us=10_000)
    with pytest.raises(UnsupportedExport, match="each side"):
        build_plan(replace(project, add_transition(project, small)))


def generate_video(executable, path, colour, tone):
    subprocess.run(
        [
            executable,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color={colour}:s=320x180:r=30:d=1",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={tone}:sample_rate=48000:d=1",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
        timeout=10,
    )


def test_combined_render_preserves_caption_timing_audio_and_resolution(
    tmp_path, ffprobe, monkeypatch
):
    ffmpeg = shutil.which("ffmpeg")
    chrome = next(
        (
            path
            for name in ("google-chrome", "chromium")
            if (path := shutil.which(name))
        ),
        None,
    )
    if not ffmpeg or not chrome or not RENDERER_PACKAGE.is_file():
        pytest.skip("Combined rendering requires local Chrome, FFmpeg, and npm ci.")
    if " ass " not in subprocess.check_output(
        [ffmpeg, "-filters"], text=True, stderr=subprocess.DEVNULL
    ):
        pytest.skip("Combined rendering requires an FFmpeg build with libass.")
    monkeypatch.setenv("REELIO_CHROME", chrome)
    left, right, output = (
        tmp_path / name for name in ("left.mp4", "right.mp4", "export.mp4")
    )
    generate_video(ffmpeg, left, "red", 330)
    generate_video(ffmpeg, right, "blue", 550)
    a, b = (probe_media(path, path.name, ffprobe) for path in (left, right))
    project = demo_project(a, b)
    project = replace(
        project,
        add_transition(
            project, transition_for(project, kind="crossfade", duration_us=400_000)
        ),
    )
    element = MotionElement(
        kind="rectangle",
        start_us=200_000,
        end_us=600_000,
        transform=Transform(x=50, y=40, width=25, height=38),
        properties=MotionProperties(background="#11FF11"),
        animations=(Animation(kind="fade_in", duration_us=100_000),),
    )
    project = replace(project, add_motion(project, element))
    label = TextElement(
        text="SYNC",
        start_us=1_200_000,
        end_us=1_750_000,
        style=TextStyle(font_size=104, y=85),
    )
    project = replace(project, add_text(project, label))
    project = replace(
        project,
        apply_audio(
            project,
            SourceSettings(
                operation="source_settings",
                enhancement=Enhancement(denoise=True),
            ),
        ),
    )
    project = replace(
        project,
        apply_audio(
            project,
            AddAudio(
                operation="add_clip",
                role="effects",
                sound="click",
                start_us=1_400_000,
                gain_db=-18,
            ),
        ),
    )
    project = replace(
        project,
        replace_camera(
            project,
            movement(project.timeline.tracks[0].clips[0], "slow-zoom"),
        ),
    )

    def render_with_opaque_frame(manifest, work, deadline, progress):
        render_motion(manifest, work, deadline, progress)
        index = next(
            number
            for number, window in enumerate(manifest.windows)
            if window.start <= 30 < window.end
        )
        frame = (
            work
            / f"motion-frames-{index}"
            / (f"frame-{30 - manifest.windows[index].start:06d}.png")
        )
        opaque = work / "opaque.png"
        subprocess.run(
            [
                ffmpeg,
                "-v",
                "error",
                "-i",
                str(frame),
                "-pix_fmt",
                "rgb24",
                "-threads",
                "1",
                "-frames:v",
                "1",
                "-update",
                "1",
                str(opaque),
            ],
            check=True,
            timeout=10,
        )
        opaque.replace(frame)

    render_motion = pipeline.render_motion
    monkeypatch.setattr(pipeline, "render_motion", render_with_opaque_frame)
    original = {path: path.read_bytes() for path in (left, right)}
    output_asset_paths = {a.id: left, b.id: right}
    reported = []
    render_mp4(
        build_plan(project),
        output_asset_paths.__getitem__,
        output,
        ffmpeg,
        progress=lambda stage, value: reported.append((stage, value)),
    )
    rendered = probe_media(output, output.name, ffprobe)
    assert (rendered.resolution.width, rendered.resolution.height) == (320, 180)
    assert (rendered.frame_rate.numerator, rendered.frame_rate.denominator) == (30, 1)
    assert rendered.duration_us == pytest.approx(2_000_000, abs=3000)
    assert rendered.video_codec == "h264" and rendered.audio_codec == "aac"
    pts = subprocess.check_output(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v",
            "-show_entries",
            "packet=pts",
            "-of",
            "csv=p=0",
            str(output),
        ],
        text=True,
        timeout=10,
    )
    assert [int(line) for line in pts.splitlines()] == list(range(60))
    assert any(stage == "Rendering motion graphics" for stage, _value in reported)
    assert all(path.read_bytes() == data for path, data in original.items())

    def frame(at):
        return subprocess.check_output(
            [
                ffmpeg,
                "-v",
                "error",
                "-ss",
                at,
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

    def pixel(image, x, y):
        offset = (y * 320 + x) * 3
        return tuple(image[offset : offset + 3])

    assert pixel(frame("0.10"), 160, 72)[0] > 200
    assert pixel(frame("0.40"), 160, 72)[1] > 200
    mixed = pixel(frame("0.95"), 10, 10)
    assert mixed[0] > 60 and mixed[2] > 45, mixed
    active = frame("1.45")
    assert any(
        min(active[offset : offset + 3]) > 170
        for offset in range(320 * 3 * 100, len(active), 3)
    )

    for time, frequency in (("0.82", 330), ("1.10", 550)):
        pcm = subprocess.check_output(
            [
                ffmpeg,
                "-v",
                "error",
                "-ss",
                time,
                "-i",
                str(output),
                "-t",
                "0.10",
                "-map",
                "0:a:0",
                "-ac",
                "1",
                "-ar",
                "48000",
                "-f",
                "s16le",
                "-",
            ],
            timeout=10,
        )
        samples = array.array("h", pcm)
        detected = sum(
            left < 0 <= right for left, right in zip(samples, samples[1:])
        ) / (len(samples) / 48000)
        assert detected == pytest.approx(frequency, abs=15)

    monkeypatch.setenv("REELIO_NODE", str(tmp_path / "missing-node"))
    failed = tmp_path / "failed.mp4"
    with pytest.raises(RenderFailed, match="Node.js"):
        render_mp4(build_plan(project), output_asset_paths.__getitem__, failed, ffmpeg)
    assert not failed.exists()
    monkeypatch.setenv("REELIO_NODE", sys.executable)
    with pytest.raises(RenderFailed, match="prepare the Remotion renderer"):
        render_mp4(build_plan(project), output_asset_paths.__getitem__, failed, ffmpeg)
    assert not failed.exists()
    assert not list(tmp_path.glob(".render-*"))


@pytest.mark.parametrize(
    ("name", "entrance"),
    [("editorial_chapter", "reveal"), ("portrait_credit", "slide")],
)
def test_editorial_presets_keep_their_exit_inside_short_elements(name, entrance):
    element = make_preset(name, 50_000, 290_000)
    assert element.properties.font_family == "DejaVu Serif"
    assert [(animation.kind, animation.edge) for animation in element.animations] == [
        (entrance, "start"),
        ("fade_out", "end"),
    ]
    assert sum(animation.duration_us for animation in element.animations) <= 240_000
    short = make_preset(name, 0, 1)
    assert short.animations[0].duration_us == 1

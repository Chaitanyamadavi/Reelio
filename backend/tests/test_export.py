import array
import shutil
import subprocess
from datetime import UTC, datetime

import pytest

from reelio_core.cut import AddClip, apply_cut
from reelio_core.errors import UnsupportedExport
from reelio_core.models import (
    FrameRate,
    MediaAsset,
    Project,
    ProjectSettings,
    Resolution,
)
from reelio_core.probe import probe_media
from reelio_render.ffmpeg import RenderFailed, build_plan, render_mp4


@pytest.fixture
def export_project():
    now = datetime.now(UTC)
    return Project(
        name="Test export",
        created_at=now,
        updated_at=now,
        settings=ProjectSettings(
            resolution=Resolution(width=64, height=48),
            frame_rate=FrameRate(numerator=30000, denominator=1001),
        ),
    )


def add(project, asset, **timing):
    timeline = apply_cut(project, AddClip(asset_id=asset.id, **timing))
    return project.model_copy(update={"timeline": timeline})


@pytest.mark.parametrize("size", [(1920, 1080), (320, 240), (720, 1280), (640, 640)])
def test_original_frame_preserves_cut_and_reflows_captions(export_project, size):
    from reelio_core.camera_models import CameraEffect
    from reelio_core.models import TextElement
    from reelio_render.subtitles import build_ass

    video = MediaAsset(
        filename="video.mp4",
        kind="video",
        has_audio=True,
        duration_us=20_000_000,
        resolution=Resolution(width=size[0], height=size[1]),
    )
    draft = add(
        export_project.model_copy(
            update={
                "assets": (video,),
                "settings": ProjectSettings(
                    resolution=Resolution(width=720, height=1280)
                ),
            }
        ),
        video,
        source_start_us=5_000_000,
        source_end_us=13_000_000,
    )
    clip = draft.timeline.tracks[0].clips[0]
    camera = CameraEffect(
        clip_id=clip.id, start_us=clip.source_start_us, end_us=clip.source_end_us
    )
    cue = TextElement(
        asset_id=video.id,
        text="Keep this caption",
        start_us=6_000_000,
        end_us=7_000_000,
    )
    timeline = draft.timeline.model_copy(
        update={"camera": (camera,), "output_aspect_ratio": "9:16", "text": (cue,)}
    )
    draft = draft.model_copy(update={"timeline": timeline})
    original = build_plan(draft, original_frame=True)
    vertical = build_plan(draft)
    assert original.resolution == video.resolution
    assert vertical.resolution == Resolution(width=720, height=1280)
    assert original.segments[0].camera is None and vertical.segments[0].camera == camera
    assert original.rate == vertical.rate
    assert original.text == vertical.text
    for plan in (original, vertical):
        assert plan.segments[0].source_start_us == 5_000_000
        assert plan.segments[0].source_duration_us == 8_000_000
        assert plan.text[0].start_us == 1_000_000
        ass = build_ass(plan.text, plan.resolution)
        assert (
            f"PlayResX: {plan.resolution.width}" in ass and "Keep this caption" in ass
        )


def test_rejects_empty_multitrack_unsupported_media_and_subframe_clips(export_project):
    with pytest.raises(UnsupportedExport, match="primary"):
        build_plan(export_project)
    video = MediaAsset(filename="video.mp4", kind="video", duration_us=1_000_000)
    still = MediaAsset(filename="still.png", kind="image")
    project = export_project.model_copy(update={"assets": (video, still)})
    with pytest.raises(UnsupportedExport, match="too short"):
        build_plan(add(project, video, source_end_us=1))
    with pytest.raises(UnsupportedExport, match="requires video"):
        build_plan(add(project, still, source_end_us=500_000))
    timeline = add(project, video, source_end_us=500_000)
    with pytest.raises(UnsupportedExport, match="primary track only"):
        build_plan(add(timeline, video, new_track_name="Second"))


def test_export_duration_clip_order_source_trim_gaps_and_audio(
    tmp_path, ffprobe, export_project
):
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg is required for export integration tests")
    encoders = subprocess.check_output(
        [ffmpeg, "-hide_banner", "-encoders"], text=True, timeout=10
    )
    if "libx264 " not in encoders:
        pytest.skip("FFmpeg must include libx264")
    red = tmp_path / "red.mp4"
    blue = tmp_path / "blue.mp4"

    def run(*args, capture=False):
        return subprocess.run(
            [ffmpeg, "-v", "error", *args],
            check=True,
            timeout=15,
            capture_output=capture,
        )

    run(
        "-f",
        "lavfi",
        "-i",
        "color=yellow:s=48x48:r=30:d=0.5",
        "-f",
        "lavfi",
        "-i",
        "color=red:s=48x48:r=30:d=0.75",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=48000:duration=1.25",
        "-filter_complex_threads",
        "1",
        "-filter_complex",
        "[0:v][1:v]concat=n=2:v=1:a=0[v]",
        "-map",
        "[v]",
        "-map",
        "2:a",
        "-c:v",
        "mpeg4",
        "-c:a",
        "aac",
        str(red),
    )
    run("-f", "lavfi", "-i", "color=blue:s=80x40:r=24:d=1", "-c:v", "mpeg4", str(blue))

    red_asset, blue_asset = (
        probe_media(path, path.name, ffprobe) for path in (red, blue)
    )
    project = export_project.model_copy(update={"assets": (red_asset, blue_asset)})
    project = add(
        project, blue_asset, timeline_start_us=1_250_000, source_end_us=500_000
    )
    project = add(
        project,
        red_asset,
        timeline_start_us=250_000,
        source_start_us=500_000,
        source_end_us=1_000_000,
    )
    output = tmp_path / "output.mp4"
    sources = {red_asset.id: red, blue_asset.id: blue}
    originals = {path: path.read_bytes() for path in sources.values()}
    render_mp4(build_plan(project), sources.__getitem__, output, ffmpeg)
    result = probe_media(output, output.name, ffprobe)
    assert result.resolution == project.settings.resolution
    assert result.frame_rate == project.settings.frame_rate
    assert (result.video_codec, result.audio_codec, result.has_audio) == (
        "h264",
        "aac",
        True,
    )
    assert result.duration_us == pytest.approx(1_735_067, abs=3000)

    def pixel(seconds):
        return run(
            "-ss",
            seconds,
            "-i",
            str(output),
            "-frames:v",
            "1",
            "-vf",
            "crop=2:2",
            "-pix_fmt",
            "rgb24",
            "-threads",
            "1",
            "-f",
            "rawvideo",
            "-",
            capture=True,
        ).stdout[:3]

    assert max(pixel("0.1")) < 25
    r, g, b = pixel("0.4")
    assert r > 180 and max(g, b) < 60
    assert max(pixel("1.0")) < 25
    r, g, b = pixel("1.4")
    assert b > 180 and max(r, g) < 60

    def peak(seconds):
        data = run(
            "-ss",
            seconds,
            "-i",
            str(output),
            "-t",
            "0.08",
            "-map",
            "0:a:0",
            "-f",
            "s16le",
            "-",
            capture=True,
        ).stdout
        return max(map(abs, array.array("h", data)))

    assert peak("0.4") > 500
    assert peak("1.0") < 50 and peak("1.4") < 50
    assert all(path.read_bytes() == data for path, data in originals.items())


def test_missing_ffmpeg_and_failed_render_leave_destination_intact(
    tmp_path, export_project
):
    asset = MediaAsset(filename="video.mp4", kind="video", duration_us=1_000_000)
    project = add(export_project.model_copy(update={"assets": (asset,)}), asset)
    output = tmp_path / "output.mp4"
    output.write_bytes(b"prior export")
    source = tmp_path / "corrupt"
    source.write_bytes(b"not a video")
    with pytest.raises(RenderFailed, match="Install FFmpeg"):
        render_mp4(
            build_plan(project),
            lambda _: source,
            output,
            str(tmp_path / "missing-ffmpeg"),
        )
    assert output.read_bytes() == b"prior export"
    assert not list(tmp_path.glob(".render-*"))
    if shutil.which("ffmpeg"):
        with pytest.raises(RenderFailed, match="corrupt or unsupported"):
            render_mp4(build_plan(project), lambda _: source, output)
        assert not list(tmp_path.glob(".render-*"))
        assert output.read_bytes() == b"prior export"

import shutil
import subprocess

import pytest

from reelio_core.probe import probe_media


def test_ffprobe_reports_video_and_audio_streams(tmp_path, ffprobe):
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg is needed to generate the video test fixture")
    path = tmp_path / "sample.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=s=32x24:r=30000/1001:d=1",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=mono:d=1",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
        timeout=10,
    )
    asset = probe_media(path, path.name, ffprobe)

    assert asset.kind == "video"
    assert asset.duration_us >= 1_000_000
    assert asset.resolution.model_dump() == {"width": 32, "height": 24}
    assert asset.frame_rate.model_dump() == {"numerator": 30000, "denominator": 1001}
    assert asset.video_codec == "mpeg4"
    assert asset.has_audio and asset.audio_codec == "aac"

    portrait = tmp_path / "portrait.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-display_rotation",
            "90",
            "-i",
            path,
            "-c",
            "copy",
            portrait,
        ],
        check=True,
        timeout=10,
    )
    upright = probe_media(portrait, portrait.name, ffprobe)
    assert upright.resolution.model_dump() == {"width": 24, "height": 32}

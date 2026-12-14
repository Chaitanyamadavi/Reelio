import json
import shutil
import subprocess
from threading import Event

import pytest

from reelio_api.automation import Automation, _sample_windows
from reelio_core.models import ProjectSettings
from reelio_core.store import ProjectStore
from reelio_director.agent import AgentCancelled


def test_bounded_windows_cover_long_recordings_and_fit_the_shot_schema():
    assert _sample_windows(4_000_000) == ((0, 8_000_000),)
    for duration in (16_000_000, 60_000_000, 7_200_000_000):
        windows = _sample_windows(duration)
        assert sum(length for _, length in windows) == 8_000_000
        assert windows[0][0] == 0
        assert windows[-1][0] + windows[-1][1] == min(duration, 3_600_000_000)
        assert all(a + length < b for (a, length), (b, _) in zip(windows, windows[1:]))


def test_rgb_only_cuts_keep_absolute_times_and_omit_identifiers(tmp_path, ffprobe):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg required")
    source = tmp_path / "private-location.mp4"
    # Green and blue have the same red channel. The other two channels change
    # at 2, 8 and 15 seconds, each in a distinct local sample.
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=lime:s=128x72:d=16:r=12,"
            "drawbox=c=blue:t=fill:enable='between(t,2,7.999)+gte(t,15)'",
            "-threads",
            "1",
            "-c:v",
            "libx264",
            str(source),
        ],
        check=True,
        timeout=10,
    )
    store = ProjectStore(tmp_path / "projects")
    project = store.create("Analysis", ProjectSettings())
    (asset,) = store.import_generated(project.id, (source,), lambda: None)
    automation = Automation()
    samples = automation._measure(store, project.id, asset, Event())
    assert [row["start_seconds"] for row in samples] == [0, 7, 14]
    assert [row["cut_times"] for row in samples] == [[2], [8], [15]]
    assert sum(row["sampled_seconds"] for row in samples) == 8
    assert all(row["cuts_near_beats"] is None for row in samples)
    assert all(row["audio_activity"] is None for row in samples)
    payload = json.dumps(samples)
    for private in (asset.filename, str(asset.id), str(project.id), str(tmp_path)):
        assert private not in payload
    assert automation._measure(store, project.id, asset, Event()) == samples
    cancelled = Event()
    cancelled.set()
    with pytest.raises(AgentCancelled):
        automation._measure(store, project.id, asset, cancelled)

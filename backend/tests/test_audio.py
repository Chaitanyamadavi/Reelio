import asyncio
import math
import shutil
import struct
import subprocess
import wave
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from reelio_api.main import app
from reelio_api.projects import get_project_store
from reelio_core.audio import (
    EditAudio,
    ExtractAudio,
    SoundDesign,
    SplitAudio,
    apply_audio,
)
from reelio_core.audio_models import (
    AudioClip,
    AudioMix,
    AudioTrack,
    Ducking,
    Enhancement,
    GainPoint,
)
from reelio_core.cut import AddClip, DeleteClip, SplitClip, apply_cut
from reelio_core.errors import InvalidEdit
from reelio_core.models import (
    MediaAsset,
    Project,
    ProjectSettings,
    Resolution,
    Timeline,
)
from reelio_core.motion import add_motion, make_preset
from reelio_core.resources import heavy_work
from reelio_core.scene_models import Layer, Scene
from reelio_core.store import ProjectStore
from reelio_render.analysis import analyze, analyze_pcm
from reelio_render.audio import enhancements
from reelio_render.ffmpeg import build_plan, render_mp4


def project(**kwargs):
    now = datetime.now(UTC)
    return Project(
        name="Audio test",
        created_at=now,
        updated_at=now,
        settings=ProjectSettings(resolution=Resolution(width=96, height=64)),
        **kwargs,
    )


def with_timeline(source, timeline):
    return source.model_copy(update={"timeline": timeline})


def test_pcm_analysis_keeps_signed_peak_and_partial_final_window(tmp_path):
    pcm = tmp_path / "partial.pcm"
    values = [0] * 160 + [-32768, 32767]
    pcm.write_bytes(struct.pack(f"<{len(values)}h", *values))
    result = analyze_pcm(pcm)
    assert result.duration_us == 20_250
    assert result.waveform == [0, 255]
    assert result.peaks_us == [20_000]
    assert result.transients_us == [20_000]


def test_audio_model_and_legacy_timeline_compatibility():
    assert Timeline.model_validate(
        {"schema_version": 1, "tracks": []}
    ).model_dump() == {
        "schema_version": 1,
        "tracks": (),
    }
    clip = AudioClip(sound="click", timeline_start_us=50_000, source_end_us=60_000)
    with pytest.raises(ValidationError, match="one imported"):
        AudioClip(source_end_us=60_000)
    with pytest.raises(ValidationError, match="fades"):
        AudioClip(sound="click", source_end_us=60_000, fade_out_us=60_001)
    with pytest.raises(ValidationError, match="overlap"):
        AudioTrack(
            name="Track",
            role="effects",
            clips=(clip, AudioClip(sound="pop", source_end_us=80_000)),
        )
    with pytest.raises(ValidationError, match="music track"):
        AudioMix(ducking=Ducking(music_track_id=clip.id))


def test_audio_clip_loop_split_preserves_phase_gain_and_edges():
    clip = AudioClip(
        sound="whoosh",
        source_end_us=350_000,
        duration_us=1_000_000,
        timeline_start_us=200_000,
        fade_in_us=100_000,
        fade_out_us=100_000,
        keyframes=(GainPoint(offset_us=800_000, gain_db=-12),),
    )
    source = project(
        timeline=Timeline(
            audio=AudioMix(
                tracks=(AudioTrack(name="Effects", role="effects", clips=(clip,)),)
            )
        )
    )
    edited = apply_audio(
        source, SplitAudio(operation="split_clip", clip_id=clip.id, at_us=700_000)
    )
    left, right = edited.audio.tracks[0].clips
    assert left.id == clip.id and left.end == right.timeline_start_us
    assert right.end == clip.end and right.loop_offset_us == 150_000
    assert right.gain_db == -7.5 and left.keyframes[-1].gain_db == -7.5
    assert left.fade_in_us == right.fade_out_us == 100_000
    assert not left.fade_out_us and not right.fade_in_us
    with pytest.raises(InvalidEdit, match="fades"):
        apply_audio(
            source,
            EditAudio(operation="edit_clip", clip_id=clip.id, fade_in_us=950_000),
        )


def test_detached_audio_follows_independent_clock_and_source_stays_suppressed():
    asset = MediaAsset(
        filename="A.mp4", kind="video", duration_us=2_000_000, has_audio=True
    )
    source = project(assets=(asset,))
    source = with_timeline(
        source, apply_cut(source, AddClip(asset_id=asset.id, source_start_us=125_000))
    )
    video = source.timeline.tracks[0].clips[0]
    source = with_timeline(
        source,
        apply_audio(source, ExtractAudio(operation="extract", video_clip_id=video.id)),
    )
    recorded = source.timeline.audio.tracks[0].clips[0]
    assert recorded.source_start_us == 125_000
    split = apply_cut(source, SplitClip(clip_id=video.id, timeline_time_us=500_000))
    assert set(split.audio.detached) == {clip.id for clip in split.tracks[0].clips}
    deleted = apply_cut(
        with_timeline(source, split),
        DeleteClip(clip_id=video.id, operation="ripple_delete"),
    )
    assert len(deleted.audio.detached) == 1
    assert deleted.audio.tracks[0].clips[0] == recorded


def test_sound_design_spacing_and_idempotence():
    asset = MediaAsset(filename="A.mp4", kind="video", duration_us=2_000_000)
    source = project(assets=(asset,))
    source = with_timeline(source, apply_cut(source, AddClip(asset_id=asset.id)))
    for time in (100_000, 180_000, 910_000):
        source = with_timeline(
            source,
            add_motion(source, make_preset("cinematic_title", time, time + 300_000)),
        )
    command = SoundDesign(operation="sound_design")
    new = apply_audio(source, command)
    assert [clip.timeline_start_us for clip in new.audio.tracks[0].clips] == [
        100_000,
        910_000,
    ]
    assert apply_audio(with_timeline(source, new), command) == new


def test_peak_waveform_silence_and_rhythmic_onsets(tmp_path):
    pcm = tmp_path / "pulse.pcm"
    values = [
        20_000
        if time >= 4000 and (time - 4000) % 4000 < 320 and (time // 8) % 2 == 0
        else 0
        for time in range(24_000)
    ]
    pcm.write_bytes(struct.pack(f"<{len(values)}h", *values))
    result = analyze_pcm(pcm)
    assert result.beats_us == [500_000, 1_000_000, 1_500_000, 2_000_000, 2_500_000]
    assert result.peaks_us == result.transients_us == result.beats_us
    assert result.silence[0].end_us == 500_000
    assert max(result.waveform) > 150 and min(result.waveform) == 0


def write_tone(path: Path, hz: int, *, active=None, amp=0.2, duration=4):
    values = []
    for index in range(48_000 * duration):
        time = index / 48_000
        value = (
            math.sin(math.tau * hz * time) * amp
            if active is None or active(time)
            else 0
        )
        values.append(round(value * 32767))
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, 48_000, 0, "NONE", ""))
        stream.writeframes(struct.pack(f"<{len(values)}h", *values))


def band(pcm, hz, start, end, rate=8_000):
    selection = pcm[round(start * rate) : round(end * rate)]
    real = sum(
        value * math.cos(math.tau * hz * i / rate) for i, value in enumerate(selection)
    )
    imaginary = sum(
        value * math.sin(math.tau * hz * i / rate) for i, value in enumerate(selection)
    )
    return 2 * math.hypot(real, imaginary) / len(selection) / 32768


def decode(output, ffmpeg):
    process = subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-i",
            str(output),
            "-map",
            "0:a:0",
            "-ar",
            "8000",
            "-ac",
            "1",
            "-f",
            "s16le",
            "-",
        ],
        check=True,
        capture_output=True,
        timeout=15,
    )
    return [value for (value,) in struct.iter_unpack("<h", process.stdout)]


def test_ffmpeg_mix_start_fades_limiter_ducking_and_loudness(tmp_path, ffprobe):
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg with libx264 is required")
    music_path, voice_path = tmp_path / "music.wav", tmp_path / "voice.wav"
    write_tone(music_path, 310, amp=0.15)
    write_tone(voice_path, 740, amp=0.12, active=lambda t: 1.2 <= t < 2.5)
    music, voice = [
        MediaAsset(
            filename=path.name, kind="audio", duration_us=4_000_000, has_audio=True
        )
        for path in (music_path, voice_path)
    ]
    resolve = {music.id: music_path, voice.id: voice_path}.__getitem__
    music_track = AudioTrack(
        name="Music",
        role="music",
        clips=(
            AudioClip(
                asset_id=music.id,
                source_end_us=1_000_000,
                duration_us=3_500_000,
                timeline_start_us=500_000,
                fade_in_us=400_000,
                fade_out_us=300_000,
            ),
        ),
    )
    voice_track = AudioTrack(
        name="Voice",
        role="voiceover",
        clips=(
            AudioClip(
                asset_id=voice.id,
                source_end_us=4_000_000,
                enhancement=Enhancement(normalize=True),
            ),
        ),
    )
    mix = AudioMix(
        tracks=(music_track, voice_track),
        ducking=Ducking(
            music_track_id=music_track.id,
            dialogue_track_id=voice_track.id,
            threshold_db=-33,
        ),
    )
    output = tmp_path / "mix.mp4"
    render_mp4(
        build_plan(project(assets=(music, voice), timeline=Timeline(audio=mix))),
        resolve,
        output,
        ffmpeg,
    )
    pcm = decode(output, ffmpeg)
    assert abs(len(pcm) / 8000 - 4) < 0.04
    assert band(pcm, 310, 0.15, 0.4) < 0.002
    assert band(pcm, 310, 0.50, 0.56) < 0.03
    baseline_bed = band(pcm, 310, 0.95, 1.13)
    assert baseline_bed > 0.07
    assert band(pcm, 310, 1.6, 2.0) < baseline_bed * 0.65
    assert band(pcm, 310, 3.35, 3.58) > baseline_bed * 0.75
    assert band(pcm, 740, 1.6, 2.0) > 0.13
    assert max(map(abs, pcm)) < 32767
    assert band(pcm, 310, 3.95, 3.99) < 0.03


def test_audio_api_undo_revision_cache_and_scheduler(tmp_path, monkeypatch, ffprobe):
    store = ProjectStore(tmp_path / "projects", ffprobe)
    source = store.create("Audio API", ProjectSettings())
    path = tmp_path / "music.wav"
    write_tone(path, 330, duration=1)

    async def ingest():
        yield path.read_bytes()

    asset = asyncio.run(store.import_media(source.id, "music.wav", ingest()))
    monkeypatch.setitem(app.dependency_overrides, get_project_store, lambda: store)
    root = f"/api/projects/{source.id}"
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get(root + "/audio").json()["mix"]["tracks"] == []
        edit = {"operation": "add_clip", "asset_id": str(asset.id)}
        success = client.post(root + "/audio/edits", json={"revision": 0, "edit": edit})
        assert success.status_code == 200 and success.json()["revision"] == 1
        assert (
            client.post(
                root + "/audio/edits", json={"revision": 0, "edit": edit}
            ).status_code
            == 409
        )
        assert (
            "audio"
            not in client.post(root + "/timeline/undo", json={"revision": 1}).json()[
                "timeline"
            ]
        )
        assert client.post(root + "/timeline/redo", json={"revision": 2}).json()[
            "timeline"
        ]["audio"]["tracks"]
        endpoint = f"{root}/audio/analysis/{asset.id}?kind=waveform"
        analyze.cache_clear()
        with heavy_work:
            assert client.get(endpoint).status_code == 409
        waveform = client.get(endpoint).json()["waveform"]
        assert max(waveform) > 35
        with heavy_work:
            assert client.get(endpoint).json()["waveform"] == waveform
        sound = client.get("/api/audio/sounds/whoosh")
        assert (
            sound.headers["content-type"] == "audio/wav"
            and sound.content[:4] == b"RIFF"
        )


def test_scene_sound_design_adds_one_rise_and_keeps_manual_effects():
    scenes = (
        Scene(
            name="Opening",
            start_us=0,
            duration_us=1_000_000,
            layers=(Layer(kind="text", text="Start"),),
        ),
        Scene(
            name="Chapter",
            start_us=1_000_000,
            duration_us=1_200_000,
            layers=(Layer(kind="text", text="Chapter"),),
        ),
        Scene(
            name="Artwork",
            start_us=2_200_000,
            duration_us=1_000_000,
            layers=(Layer(kind="shape"),),
        ),
    )
    manual = AudioClip(sound="click", source_end_us=65_000)
    audio = AudioMix(
        tracks=(AudioTrack(name="Manual cue", role="effects", clips=(manual,)),)
    )
    original = project(timeline=Timeline(scenes=scenes, audio=audio))
    recipe = SoundDesign(operation="sound_design", include_scenes=True)
    adjusted = apply_audio(original, recipe)
    assert adjusted.audio.tracks[0].clips == (manual,)
    (rise,) = adjusted.audio.tracks[1].clips
    assert (rise.sound, rise.timeline_start_us) == ("rise", 1_000_000)
    assert apply_audio(with_timeline(original, adjusted), recipe) == adjusted


def test_speech_focus_reduces_rumble_and_keeps_midrange():
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg is required for the audio filter check.")
    rate = 48_000
    tone = f"aevalsrc=0.2*sin(2*PI*40*t)+0.2*sin(2*PI*1000*t):s={rate}:d=2"
    filters = enhancements(Enhancement(speech_focus=True))
    output = subprocess.check_output(
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            tone,
            "-af",
            ",".join(filters),
            "-f",
            "s16le",
            "-c:a",
            "pcm_s16le",
            "-",
        ],
        timeout=10,
    )
    steady = [value for (value,) in struct.iter_unpack("<h", output)][rate : 2 * rate]

    def amplitude(hz):
        cosine = sum(
            value * math.cos(math.tau * hz * index / rate)
            for index, value in enumerate(steady)
        )
        sine = sum(
            value * math.sin(math.tau * hz * index / rate)
            for index, value in enumerate(steady)
        )
        return 2 * math.hypot(cosine, sine) / (rate * 32768)

    assert Enhancement().model_dump().get("speech_focus") is None
    assert amplitude(40) < 0.05
    assert amplitude(1000) == pytest.approx(0.2, abs=0.01)

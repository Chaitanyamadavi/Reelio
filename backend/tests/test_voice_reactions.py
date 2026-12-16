from uuid import uuid4

import numpy as np
import pytest

from reelio_clipping.analysis import structure
from reelio_clipping.candidates import Source, deduplicate
from reelio_clipping.highlights import (
    distinct_picks,
    highlight_candidates,
    reaction_candidates,
)
from reelio_clipping.models import CandidateRequest, Signal, VoiceSample
from reelio_clipping.voice import reactions, voice_samples
from reelio_core.models import MediaAsset, TimedText
from reelio_render.analysis import RATE

SECOND = 1_000_000


def test_pcm_voice_measurement_rejects_tones_noise_and_spikes(tmp_path):
    t = np.arange(RATE) / RATE

    # A varying harmonic envelope and fundamental, shifted up in pitch and level.
    def voiced(pitch, gain):
        phase = 2 * np.pi * (pitch * t + 0.6 * np.sin(2 * np.pi * 3 * t))
        return gain * (
            np.sin(phase)
            + (0.55 + 0.42 * np.sin(2 * np.pi * 5 * t)) * np.sin(2 * phase)
            + 0.48 * np.sin(4 * phase)
            + 0.28 * np.sin(7 * phase)
        )

    noise = np.random.default_rng(2).uniform(-0.9, 0.9, RATE)
    tone = np.sin(2 * np.pi * 440 * t)
    chord = 0.3 * (tone + np.sin(2 * np.pi * 554 * t) + np.sin(2 * np.pi * 659 * t))
    effect = 0.9 * np.sin(2 * np.pi * (280 * t + 250 * t**2))
    spike = np.where(t < 0.07, voiced(280, 0.32), 0)
    pcm = np.concatenate(
        [tone, chord, noise, effect, spike, voiced(150, 0.06), voiced(210, 0.30)]
    )
    path = tmp_path / "voice.pcm"
    (pcm * 30000).astype("<i2").tofile(path)
    values = voice_samples(path)
    assert set(values) == {5 * SECOND, 6 * SECOND}
    normal, raised = values.values()
    assert normal.pitch_hz == pytest.approx(150, abs=5)
    assert raised.pitch_hz == pytest.approx(210, abs=5)
    assert raised.level_db - normal.level_db == pytest.approx(14, abs=1)
    assert raised.pitch_span_st > 0 and raised.voiced_ms > 500


def recording(cues=()):
    asset = MediaAsset(
        filename="mixed.mp4", kind="video", has_audio=True, duration_us=90 * SECOND
    )
    normal = VoiceSample(
        voiced_ms=480, level_db=-28, pitch_hz=155, pitch_span_st=1.1, modulation_db=5
    )
    signals = [
        Signal(
            start_us=i * SECOND,
            end_us=(i + 1) * SECOND,
            voice=normal if 44 <= i < 57 else None,
            activity=float(32 <= i < 34),
            audio=float(32 <= i < 34),
            peaks=5 if 32 <= i < 34 else 0,
        )
        for i in range(90)
    ]
    return Source(
        asset,
        signals=signals,
        regions=[(0, asset.duration_us)],
        cues=list(structure(asset.id, cues)),
    )


def add_voice(source, t, **changes):
    voice = source.signals[45].voice.model_copy(update=changes)
    source.signals[t] = source.signals[t].model_copy(update={"voice": voice})


def test_loudness_alone_or_brief_change_never_earns_voice_impact():
    source = recording(
        [
            TimedText(
                text="Even a caption is not acoustic evidence.",
                start_us=31 * SECOND,
                end_us=34 * SECOND,
            )
        ]
    )
    for t in range(58, 62):
        add_voice(source, t, level_db=-6)
    add_voice(source, 70, level_db=-9, pitch_hz=240, voiced_ms=160)
    assert not list(reactions(source))


def test_without_nearby_speech_requires_sustained_pitch_and_level_variation():
    source = recording()
    add_voice(source, 15, pitch_span_st=6, modulation_db=10)
    add_voice(source, 28, pitch_span_st=1, modulation_db=20)
    source.signals = source.signals[:40]
    (event,) = reactions(source)
    assert event.start_us == 15 * SECOND
    assert "10.0 dB level range" in event.evidence
    assert "nearby voice" not in event.evidence


def test_ranks_separate_reactions_and_merges_repeated_bursts():
    source = recording()
    add_voice(source, 20, level_db=-22, pitch_hz=180)
    for t in (72, 74, 75):
        add_voice(source, t, level_db=-14, pitch_hz=215)
    picks = list(
        reaction_candidates(source, CandidateRequest(revision=0), None, uuid4())
    )
    first, second = distinct_picks(deduplicate(picks, 40))
    assert first.start_us < 72 * SECOND and first.end_us > 76 * SECOND
    assert second.start_us < 20 * SECOND < second.end_us < first.start_us
    assert first.score > second.score


@pytest.mark.parametrize("timed", [False, True])
def test_reaction_anchors_cross_chunk_boundary_and_preserve_setup_and_payoff(timed):
    lines = [
        TimedText(
            text="Why start the timer now?", start_us=3 * SECOND, end_us=6 * SECOND
        ),
        TimedText(
            text="Because the clock starts when the door opens.",
            start_us=6 * SECOND,
            end_us=12 * SECOND,
        ),
        TimedText(
            text="We have one second left.", start_us=51 * SECOND, end_us=58 * SECOND
        ),
        TimedText(text="We made it!", start_us=59 * SECOND, end_us=62 * SECOND),
        TimedText(
            text="That was a close finish.", start_us=63 * SECOND, end_us=70 * SECOND
        ),
    ]
    source = recording(lines if timed else ())
    for t in (59, 60, 62):
        add_voice(source, t, level_db=-15, pitch_hz=210)
    job = uuid4()
    settings = CandidateRequest(revision=0)
    (pick,) = reaction_candidates(source, settings, None, job)
    assert pick.start_us <= (51 if timed else 53) * SECOND
    assert pick.end_us >= (70 if timed else 68) * SECOND
    assert pick.components["voice_impact"] > 0.9
    assert "+13.0 dB" in pick.explanations[0] and "semitones" in pick.explanations[0]
    assert ("timed dialogue" in pick.explanations[0]) == timed
    auto = distinct_picks(
        deduplicate(highlight_candidates(source, settings, None, job), 40)
    )
    assert auto[0].id == pick.id
    assert len(auto) == (2 if timed else 1)
    if timed:
        assert (
            auto[1].excerpt.startswith("Why")
            and "voice_impact" not in auto[1].components
        )

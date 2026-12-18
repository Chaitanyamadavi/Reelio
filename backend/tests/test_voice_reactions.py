from uuid import uuid4

import numpy as np
import pytest

from reelio_clipping.analysis import structure
from reelio_clipping.candidates import Source, deduplicate
from reelio_clipping.highlights import (
    distinct_picks,
    highlight_candidates,
    rank_shorts,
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


def test_moving_picture_boosts_only_nearby_reactions_in_auto():
    source = recording()
    for index in (13, 14, 71, 72):
        add_voice(source, index, level_db=-19, pitch_hz=200)
    for index in (7, 8, 9, 69, 70, 71):
        source.signals[index] = source.signals[index].model_copy(
            update={"visual": 0.26}
        )
    job, settings = uuid4(), CandidateRequest(revision=0)
    voice, _, reason = rank_shorts(source, settings, job, "voice_reactions")
    assert len(voice) == 2 and "vocal delivery" in reason
    assert voice[0].score == voice[1].score
    auto, _, _ = rank_shorts(source, settings, job, "auto")
    assert len(auto) == 2
    assert auto[0].id == voice[1].id and auto[0].score > voice[1].score
    assert "Motion peaks near" in auto[0].explanations[0]
    assert auto[1].score == voice[0].score


def test_full_pool_precedes_storage_limit_and_skips_repeated_dialogue():
    # More than 40 top-scoring renditions of one Q&A must not obscure
    # distinct moments in the last section of the recording.
    cues = [
        TimedText(
            text=text,
            start_us=(offset + start) * SECOND,
            end_us=(offset + end) * SECOND,
        )
        for offset in range(0, 1000, 20)
        for start, end, text in (
            (1, 5, "Why are we testing this recording again?"),
            (5, 13, "Because each run measures how fast the camera moves."),
        )
    ]
    asset = MediaAsset(filename="long.mp4", kind="video", duration_us=1180 * SECOND)
    signals = [
        Signal(
            start_us=i * SECOND,
            end_us=(i + 1) * SECOND,
            visual=0.18 if i >= 1000 and 6 <= i % 20 < 13 else 0,
        )
        for i in range(1180)
    ]
    source = Source(
        asset,
        signals=signals,
        cues=list(structure(asset.id, cues)),
        regions=[(0, asset.duration_us)],
    )
    request = CandidateRequest(revision=0, limit=40)
    picks, pool, reason = rank_shorts(source, request, uuid4(), "auto")
    assert len(pool) == 40 and len(picks) == 10 and reason is None
    assert pool[:10] == picks
    assert len({item.id for item in pool}) == 40
    assert sum("Why" in item.excerpt for item in picks) == 1
    assert max(item.end_us for item in picks) > 1170 * SECOND


def test_local_motion_peaks_survive_a_louder_chapter_but_nearby_cuts_do_not():
    source = recording()
    for i, signal in enumerate(source.signals):
        source.signals[i] = signal.model_copy(
            update={
                "voice": None,
                "visual": 0.17 if 60 <= i < 66 or 70 <= i < 76 else 0,
                "activity": float(i < 55),
                "audio": float(i < 55),
            }
        )
    settings = CandidateRequest(revision=0, limit=40)
    picks, pool, reason = rank_shorts(source, settings, uuid4(), "auto")
    # Both raw events survive, but their extended context overlaps too much.
    assert len(pool) == 2 and all(c.end_us - c.start_us >= 15 * SECOND for c in pool)
    assert pool[0].moment_us < pool[1].moment_us
    assert len(picks) == 1 and "repeat" in reason
    assert picks[0].start_us >= 55 * SECOND
    assert not rank_shorts(source, settings, uuid4(), "voice_reactions")[0]


def test_flat_audio_and_flashes_do_not_pad_the_result():
    source = recording()
    for i, signal in enumerate(source.signals):
        source.signals[i] = signal.model_copy(
            update={
                "voice": None,
                "visual": float(i % 10 == 0),
                "cuts": int(i % 10 == 0),
                "audio": float(i % 20 < 8),
                "activity": float(i % 20 < 8),
            }
        )
    picks, pool, reason = rank_shorts(
        source, CandidateRequest(revision=0), uuid4(), "auto"
    )
    assert not picks and not pool and reason


def test_quiet_speech_can_bridge_pauses_without_a_transcript():
    source = recording()
    for t in (4, 5, 7, 8, 9, 10, 11):
        add_voice(source, t)
        source.signals[t] = source.signals[t].model_copy(
            update={"activity": 0.29, "audio": 0.06}
        )
    picks, _, _ = rank_shorts(source, CandidateRequest(revision=0), uuid4(), "auto")
    assert any(
        item.start_us < 4 * SECOND and item.end_us >= 12 * SECOND for item in picks
    )


def test_two_independent_events_can_replace_one_overlong_cut():
    from reelio_clipping.models import Candidate

    asset_id = uuid4()

    def moment(a, b, score):
        return Candidate(
            asset_id=asset_id,
            start_us=a * SECOND,
            end_us=b * SECOND,
            score=score,
            components={"visual": 0.4},
            explanations=("Motion",),
        )

    first = moment(0, 9, 0.8)
    last = moment(15, 24, 0.7)
    long = moment(0, 24, 0.9)
    assert distinct_picks([long, first, last]) == [first, last]
    reaction = long.model_copy(update={"components": {"voice_impact": 0.9}})
    assert distinct_picks([reaction, first, last]) == [reaction]


def test_requested_fifteen_distinct_actions():
    asset = MediaAsset(filename="long.mp4", kind="video", duration_us=320 * SECOND)
    source = Source(
        asset,
        signals=[
            Signal(
                start_us=i * SECOND,
                end_us=(i + 1) * SECOND,
                visual=0.22 if 6 <= i % 20 < 13 else 0,
            )
            for i in range(320)
        ],
        regions=[(0, asset.duration_us)],
    )
    picks, pool, reason = rank_shorts(
        source, CandidateRequest(revision=0, limit=40), uuid4(), "auto", 15
    )
    assert len(picks) == 15 and picks == pool[:15] and reason is None
    assert len({item.start_us // (20 * SECOND) for item in picks}) == 15


@pytest.mark.parametrize("duration", [14_999_999, 15_000_000, 60_250_000])
def test_short_visual_event_at_source_edges(duration):
    asset = MediaAsset(filename="edge.mp4", kind="video", duration_us=duration)
    source = Source(
        asset,
        signals=[
            Signal(
                start_us=t,
                end_us=min(duration, t + SECOND),
                reveal=1 if t == 0 or t == 60 * SECOND else 0,
            )
            for t in range(0, duration, SECOND)
        ],
        regions=[(0, duration)],
    )
    picks, _, reason = rank_shorts(
        source, CandidateRequest(revision=0), uuid4(), "visual_first", 2
    )
    if duration < 15 * SECOND:
        assert not picks and "15 seconds" in reason
        return
    assert len(picks) == (2 if duration > 60 * SECOND else 1)
    assert picks[0].start_us == 0 and picks[-1].end_us == duration
    assert all(p.end_us - p.start_us >= 15 * SECOND for p in picks)


def test_nearby_reveals_share_only_context_and_ignore_a_recut():
    source = recording()
    for at in (12, 14, 25):
        source.signals[at] = source.signals[at].model_copy(update={"reveal": 0.9})
    picks, _, _ = rank_shorts(
        source, CandidateRequest(revision=0), uuid4(), "visual_first", 2
    )
    assert {p.moment_us for p in picks} == {12 * SECOND, 25 * SECOND}
    assert picks[0].end_us > picks[1].start_us


def test_short_turn_beats_routine_dialogue_and_noisy_audio():
    source = recording(
        [
            TimedText(
                text="We went walking to the store today.",
                start_us=SECOND,
                end_us=6 * SECOND,
            ),
            TimedText(
                text="The map was perfectly accurate.",
                start_us=23 * SECOND,
                end_us=26 * SECOND,
            ),
            TimedText(
                text="But then we realized it was upside down.",
                start_us=26 * SECOND,
                end_us=30 * SECOND,
            ),
        ]
    )
    picks, _, _ = rank_shorts(source, CandidateRequest(revision=0), uuid4(), "auto", 2)
    assert "But then" in picks[0].explanations[0]
    assert picks[0].start_us <= 23 * SECOND and picks[0].end_us >= 30 * SECOND
    assert picks[1].lower_confidence


def test_held_reveal_keeps_following_action_without_a_long_still_opening():
    source = recording()
    for t in range(24, 31):
        source.signals[t] = source.signals[t].model_copy(
            update={
                "reveal": float(t == 24),
                "visual": 0.14 if t > 24 else 0,
            }
        )
    picks, _, _ = rank_shorts(
        source, CandidateRequest(revision=0), uuid4(), "visual_first", 1
    )
    assert 20 * SECOND <= picks[0].start_us <= 24 * SECOND
    assert picks[0].end_us >= 31 * SECOND


def test_modulated_low_reaction_does_not_need_loudness_or_words():
    source = recording()
    add_voice(source, 25, pitch_hz=100, modulation_db=9, voiced_ms=720)
    (event,) = reactions(source)
    assert event.start_us == 25 * SECOND

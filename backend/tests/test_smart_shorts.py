from itertools import pairwise
from uuid import uuid4

import pytest
from pydantic import ValidationError

from reelio_clipping.analysis import structure
from reelio_clipping.candidates import Source
from reelio_clipping.highlights import rank_shorts
from reelio_clipping.models import (
    Candidate,
    CandidateRequest,
    ShortWindow,
    Signal,
    Style,
)
from reelio_clipping.production import _camera, cut_ranges
from reelio_core.models import Clip, MediaAsset, TimedText
from reelio_intelligence.models import Clip as IndexedClip
from reelio_intelligence.models import Moment

S = 1_000_000


def recording(duration=360, cues=()):
    asset = MediaAsset(filename="event.mp4", kind="video", duration_us=duration * S)
    return Source(
        asset=asset,
        regions=[(0, duration * S)],
        cues=list(structure(asset.id, cues)),
        signals=[
            Signal(
                start_us=i * S,
                end_us=(i + 1) * S,
                visual=0.27 if 8 <= i % 24 < 16 else 0,
            )
            for i in range(duration)
        ],
    )


def rank(source, window, **kwargs):
    return rank_shorts(
        source,
        CandidateRequest(revision=0, limit=40),
        uuid4(),
        "auto",
        15,
        window=window,
        **kwargs,
    )


def test_disjoint_duration_bounded_picks_and_rejections():
    source = recording()
    with pytest.raises(ValidationError):
        ShortWindow(min_seconds=31, max_seconds=30)
    window = ShortWindow(min_seconds=20, max_seconds=20)
    picks, pool, reason = rank(source, window)
    assert len(picks) == 15 and not reason
    assert pool[:15] == picks
    assert all(p.end_us - p.start_us == 20 * S for p in pool)
    assert all(
        left.end_us <= right.start_us
        for left, right in pairwise(sorted(picks, key=lambda p: p.start_us))
    )
    rejected = picks[0].moment_us
    fewer, pool, reason = rank(source, window, rejected=(rejected,))
    assert len(fewer) == 14 and "Rejected" in reason
    assert not any(c.start_us <= rejected < c.end_us for c in pool)
    assert not rank(recording(17), window)[0]


def test_dialogue_preserves_answer_and_does_not_cut_an_overlong_reply():
    cues = [
        TimedText(start_us=2 * S, end_us=6 * S, text="Why did the gate open?"),
        TimedText(
            start_us=6 * S,
            end_us=19 * S,
            text="Because the engineer finally repaired the broken switch.",
        ),
    ]
    source = recording(32, cues)
    for i, s in enumerate(source.signals):
        source.signals[i] = s.model_copy(update={"visual": 0})
    picks, _, _ = rank(source, ShortWindow(min_seconds=18, max_seconds=23))
    assert len(picks) == 1
    assert picks[0].start_us <= 2 * S and picks[0].end_us >= 19 * S
    assert picks[0].components["hook"] >= 0.8
    assert "switch" in picks[0].excerpt
    assert not rank(source, ShortWindow(max_seconds=15))[0]


def test_indexed_reveal_beats_isolated_sound_in_auto_and_visual_modes():
    source = recording(60)
    for i, s in enumerate(source.signals):
        source.signals[i] = s.model_copy(
            update={"visual": 0, "impact": 1 if i == 7 else 0}
        )
    match = IndexedClip(
        asset_id=source.asset.id,
        start_us=38 * S,
        end_us=48 * S,
        score=0.54,
        evidence=Moment(
            start_us=42 * S,
            end_us=43 * S,
            scene=4,
            shot="medium",
            motion=0.25,
            saliency=(0.75, 0.3, 0.8),
            subjects=(),
            energy_dbfs=None,
            silence_fraction=None,
            voiced_ms=0,
            text="",
            events=("return",),
            concepts=(),
        ),
    )
    for mode in ["auto", "visual_first"]:
        picks, _, _ = rank_shorts(
            source,
            CandidateRequest(revision=0),
            uuid4(),
            mode,
            window=ShortWindow(),
            matches=[match],
        )
        assert picks[0].moment_us == 42 * S and "Indexed" in picks[0].explanations[0]
        assert len(picks) == 1


def test_pacing_preserves_speech_picture_and_payoff():
    source = recording(
        30, [TimedText(start_us=3 * S, end_us=5 * S, text="Quiet line.")]
    )
    candidate = Candidate(
        asset_id=source.asset.id,
        start_us=0,
        end_us=30 * S,
        score=0.9,
        components={},
        explanations=(),
        window=ShortWindow(min_seconds=18),
        moment_us=24 * S,
    )
    durations = []
    for pacing in ("off", "balanced", "brisk"):
        kept = cut_ranges(
            candidate,
            [(1 * S, 7 * S), (9 * S, 14 * S), (20 * S, 28 * S)],
            source.cues,
            Style(name="Test", cut=pacing),
            source.signals,
        )
        for a, b in [(3, 5), (9, 14), (23, 25)]:
            assert any(left <= a * S and right >= b * S for left, right in kept)
        durations.append(sum(right - left for left, right in kept))
    assert durations[0] > durations[1] > durations[2] >= 18 * S


def test_face_hold_then_action_and_hard_cut_reset():
    clip = Clip(
        asset_id=uuid4(), source_start_us=0, source_end_us=5 * S, timeline_start_us=0
    )
    signals = [
        Signal(
            start_us=i * S,
            end_us=(i + 1) * S,
            action_x=0.8,
            action_y=0.4,
            face_x=0.2 if not i else None,
            face_y=0.3 if not i else None,
            cuts=int(i == 3),
        )
        for i in range(5)
    ]
    effect = _camera(clip, Style(name="Test", camera="auto"), signals)
    assert effect.transform.x == 0.2
    assert effect.keyframes[0].offset_us == 2 * S and 0.2 < effect.keyframes[0].x < 0.8
    assert effect.keyframes[1].offset_us == 3 * S - 1
    assert effect.keyframes[2].x == 0.8

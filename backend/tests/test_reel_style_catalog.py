from typing import get_args
from uuid import uuid4

import pytest

from reelio_clipping.models import (
    Candidate,
    Produce,
    Recommendation,
    Signal,
    Style,
    StyleName,
)
from reelio_clipping.production import STYLES, cut_ranges, get_style


@pytest.mark.parametrize("identifier", get_args(StyleName))
def test_builtin_style_round_trip(identifier):
    style = get_style(None, identifier)
    assert Style.model_validate_json(style.model_dump_json()) == style
    assert Produce(revision=0, style_id=identifier).style_id == identifier
    assert Recommendation(style=identifier).style == identifier


def test_catalog_matches_public_style_schema():
    assert set(STYLES) == set(get_args(StyleName))


def test_reel_presets_have_distinct_treatments():
    assert STYLES["kinetic-caption-reel"].captions == "karaoke"
    assert STYLES["rapid-product-reel"].target_duration_us == 15_000_000
    assert STYLES["creator-process-reel"].transitions
    assert STYLES["micro-story-reel"].visual_preset == "cinematic-portrait"
    assert STYLES["recap-montage"].captions is None


@pytest.mark.parametrize(
    "identifier", ["creator-process-reel", "rapid-product-reel", "recap-montage"]
)
def test_sampled_shot_styles_keep_range_and_skip_short_segments(identifier):
    style = STYLES[identifier]
    candidate = Candidate(
        asset_id=uuid4(),
        start_us=200_000,
        end_us=5_300_000,
        score=1,
        components={},
        explanations=(),
    )
    signals = [
        Signal(
            start_us=index * 1_000_000,
            end_us=(index + 1) * 1_000_000,
            cuts=int(index in {0, 2, 4, 5}),
        )
        for index in range(6)
    ]
    assert cut_ranges(candidate, (), (), style, signals) == [
        (200_000, 2_000_000),
        (2_000_000, 4_000_000),
        (4_000_000, 5_300_000),
    ]
    assert cut_ranges(candidate, (), (), style) == [(200_000, 5_300_000)]

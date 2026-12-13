from typing import get_args

import pytest

from reelio_clipping.models import Produce, Recommendation, Style, StyleName
from reelio_clipping.production import STYLES, get_style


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

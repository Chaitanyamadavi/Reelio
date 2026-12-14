from uuid import uuid4

from reelio_clipping.broll import place_broll
from reelio_clipping.models import Segment
from reelio_core.models import MediaAsset, TimedText, WordTiming


def segment(text, start, end, words=()):
    return Segment(
        asset_id=uuid4(),
        cue=TimedText(text=text, start_us=start, end_us=end, words=words),
    )


def test_broll_uses_retained_cues_and_maps_them_to_the_cut_timeline():
    primary = MediaAsset(
        filename="Paper detail.mp4", kind="video", duration_us=2_000_000
    )
    fallback = MediaAsset(filename="Desk.png", kind="image")
    unrelated = MediaAsset(filename="Video 01.mp4", kind="video", duration_us=5_000_000)
    cues = [
        segment("The desk", 2_100_000, 3_800_000),
        segment(
            "Look at the paper",
            4_000_000,
            6_500_000,
            (
                WordTiming(text="Look", start_us=4_000_000, end_us=4_250_000),
                WordTiming(text="at", start_us=4_300_000, end_us=4_500_000),
                WordTiming(text="the", start_us=4_600_000, end_us=4_900_000),
                WordTiming(text="paper", start_us=5_000_000, end_us=5_700_000),
            ),
        ),
    ]

    placements = place_broll(
        (unrelated, fallback, primary),
        cues,
        [(0, 2_000_000), (4_000_000, 8_000_000)],
        1_000_000,
    )

    (placed,) = placements
    assert placed.asset.id == primary.id
    assert placed.start_us == 3_500_000
    assert placed.duration_us == 2_000_000
    layer = placed.layer(3_000_000)
    assert layer.kind == "video"
    assert layer.fit == "cover"
    assert (layer.start_us, layer.end_us, layer.source_end_us) == (
        500_000,
        2_500_000,
        2_000_000,
    )


def test_broll_skips_generic_names_and_keeps_content_opening_and_budget():
    short_clip = MediaAsset(filename="Fold.mp4", kind="video", duration_us=999_999)
    still = MediaAsset(filename="Fold detail.png", kind="image")
    generic = MediaAsset(filename="Video 01.mp4", kind="video", duration_us=5_000_000)
    cues = [segment("This video shows the fold", 0, 3_000_000)]

    assert place_broll((generic, short_clip), cues, [(0, 4_500_000)], 0) == []
    (placed,) = place_broll((generic, short_clip, still), cues, [(0, 4_500_000)], 0)
    assert placed.asset == still
    assert placed.start_us == 1_000_000
    assert placed.duration_us == 1_500_000
    assert placed.layer(0).source_end_us is None

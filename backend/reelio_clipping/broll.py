from dataclasses import dataclass
from pathlib import Path

from reelio_core.models import MediaAsset
from reelio_core.motion_models import Transform
from reelio_core.scene_models import Layer

from .analysis import terms
from .models import Segment

COMMON = frozenset(
    "and are broll clip for from have image into its jpg this that the their then "
    "there they take than them those use video was were what when where which with "
    "would your shot shows footage file copy".split()
)
MIN_INSERT_US = 1_000_000
MAX_INSERT_US = 2_400_000


@dataclass(frozen=True)
class Placement:
    asset: MediaAsset
    start_us: int
    duration_us: int

    def layer(self, origin: int) -> Layer:
        offset = self.start_us - origin
        return Layer(
            kind=self.asset.kind,
            name=self.asset.filename[:100],
            asset_id=self.asset.id,
            start_us=offset,
            end_us=offset + self.duration_us,
            source_end_us=self.duration_us if self.asset.kind == "video" else None,
            transform=Transform(width=100, height=100),
            fit="cover",
        )


def place_broll(
    assets: tuple[MediaAsset, ...],
    cues: list[Segment],
    ranges: list[tuple[int, int]],
    opening: int,
) -> list[Placement]:
    """Match descriptive asset names to spoken transcript cues on retained source."""
    available = [
        (asset, terms(Path(asset.filename).stem) - COMMON)
        for asset in assets
        if asset.kind == "image" or (asset.duration_us or 0) >= MIN_INSERT_US
    ]
    placements = []
    position = opening
    next_insert = opening + MIN_INSERT_US
    budget = sum(end - start for start, end in ranges) // 3
    for left, right in ranges:
        for segment in cues:
            if len(placements) == 3 or not available or budget < MIN_INSERT_US:
                return placements
            cue = segment.cue
            if cue.end_us <= left or cue.start_us >= right:
                continue
            cue_words = terms(cue.text) - COMMON
            best = max(
                available, key=lambda item: (len(item[1] & cue_words), -len(item[1]))
            )
            asset, keywords = best
            if not keywords & cue_words:
                continue
            matched_words = (
                word.start_us for word in cue.words if terms(word.text) & keywords
            )
            match_time = max(cue.start_us, next(matched_words, cue.start_us) - 500_000)
            start = max(left + 200_000, match_time, left + next_insert - position)
            end = min(right - 200_000, cue.end_us + 500_000)
            duration = min(
                MAX_INSERT_US,
                budget,
                end - start,
                asset.duration_us or MAX_INSERT_US,
            )
            if duration < MIN_INSERT_US:
                continue
            timeline_start = position + start - left
            placements.append(Placement(asset, timeline_start, duration))
            available.remove(best)
            next_insert = timeline_start + duration + MIN_INSERT_US
            budget -= duration
        position += right - left
    return placements

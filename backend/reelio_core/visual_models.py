from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, StringConstraints, model_validator

from .camera_models import Region
from .schema import Colour, Duration, SchemaV1, Timestamp

Unit = Annotated[float, Field(strict=True, ge=0, le=1)]
Bipolar = Annotated[float, Field(strict=True, ge=-1, le=1)]
Layer = Annotated[int, Field(strict=True, ge=0, le=32)]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
EffectKind = Literal[
    "vignette",
    "film-grain",
    "blur",
    "background-blur",
    "glow",
    "diffusion",
    "tint",
    "desaturate",
    "pixelate",
    "letterbox",
]
ColorPreset = Literal[
    "natural",
    "cinematic",
    "teal-and-orange",
    "warm-film",
    "cool-documentary",
    "vintage",
    "high-contrast",
    "soft-portrait",
    "monochrome",
    "silver-print",
    "clean-product",
]
VisualPreset = Literal[
    "cinematic-portrait",
    "clean-product",
    "film-look",
    "soft-documentary",
    "premium-talking-head",
    "background-blur",
    "behind-subject-typography",
]


class ColorControls(SchemaV1):
    brightness: Bipolar = 0
    exposure: Annotated[float, Field(strict=True, ge=-2, le=2)] = 0
    contrast: Bipolar = 0
    saturation: Bipolar = 0
    temperature: Bipolar = 0
    tint: Bipolar = 0
    gamma: Bipolar = 0
    highlights: Bipolar = 0
    shadows: Bipolar = 0
    black: Bipolar = 0
    white: Bipolar = 0
    red: Bipolar = 0
    green: Bipolar = 0
    blue: Bipolar = 0
    sharpening: Unit = 0


class Grade(SchemaV1):
    clip_id: UUID | None = None
    controls: ColorControls = Field(default_factory=ColorControls)
    lut: Digest | None = None
    lut_intensity: Unit = 1


class VisualKeyframe(SchemaV1):
    offset_us: Timestamp
    intensity: Unit


class VisualEffect(SchemaV1):
    id: UUID = Field(default_factory=uuid4)
    clip_id: UUID
    kind: EffectKind
    start_us: Timestamp
    end_us: Duration
    intensity: Unit = 0.35
    color: Colour = "#F2B078"
    layer: Layer = 0
    keyframes: Annotated[tuple[VisualKeyframe, ...], Field(max_length=16)] = ()

    @model_validator(mode="after")
    def validate_window(self):
        duration = self.end_us - self.start_us
        if duration <= 0:
            raise ValueError("The visual effect must end after it begins.")
        offsets = [key.offset_us for key in self.keyframes]
        if offsets != sorted(set(offsets)) or any(
            offset > duration for offset in offsets
        ):
            raise ValueError(
                "Visual keyframes require distinct, ordered offsets inside the effect."
            )
        return self


class SegmentationSettings(SchemaV1):
    interval_us: Annotated[int, Field(strict=True, ge=100_000, le=2_000_000)] = 200_000
    confidence: Annotated[float, Field(strict=True, ge=0.3, le=0.85)] = 0.55
    smoothing: Unit = 0.45
    fallback: Literal["error", "original"] = "original"


class VisualMask(SchemaV1):
    clip_id: UUID
    kind: Literal["rectangle", "ellipse", "person"] = "ellipse"
    region: Region = Field(
        default_factory=lambda: Region(x=0.25, y=0.1, width=0.5, height=0.8)
    )
    invert: bool = False
    feather: Annotated[float, Field(strict=True, ge=0, le=0.12)] = 0.025
    expansion: Annotated[float, Field(strict=True, ge=-0.1, le=0.1)] = 0
    segmentation: SegmentationSettings = Field(default_factory=SegmentationSettings)
    background_color: Colour | None = None
    background_asset_id: UUID | None = None

    @model_validator(mode="after")
    def one_background(self):
        if self.background_color and self.background_asset_id:
            raise ValueError("Choose one replacement background.")
        return self


class ElementDepth(SchemaV1):
    kind: Literal["text", "motion"]
    element_id: UUID


class VisualSettings(SchemaV1):
    grades: Annotated[tuple[Grade, ...], Field(max_length=201)] = ()
    effects: Annotated[tuple[VisualEffect, ...], Field(max_length=64)] = ()
    masks: Annotated[tuple[VisualMask, ...], Field(max_length=200)] = ()
    behind: Annotated[tuple[ElementDepth, ...], Field(max_length=64)] = ()

    @model_validator(mode="after")
    def unique_entries(self):
        for keys in (
            [item.clip_id for item in self.grades],
            [item.id for item in self.effects],
            [item.clip_id for item in self.masks],
            [(item.kind, item.element_id) for item in self.behind],
        ):
            if len(keys) != len(set(keys)):
                raise ValueError("Visual entries must be unique.")
        masks = {item.clip_id for item in self.masks}
        if any(
            item.kind == "background-blur" and item.clip_id not in masks
            for item in self.effects
        ):
            raise ValueError("Background blur requires a mask on the same clip.")
        if self.behind and not masks:
            raise ValueError("Behind-subject graphics require at least one mask.")
        return self

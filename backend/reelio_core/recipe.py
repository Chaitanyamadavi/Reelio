"""Portable, declarative editing instructions. All times are integer microseconds."""

from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool

from .schema import Colour, SchemaV1, Timestamp
from .visual_models import ColorPreset

Intensity = Literal["minimal", "balanced", "aggressive", "cinematic"]


class LibraryOrigin(SchemaV1):
    id: UUID
    version: int = Field(strict=True, ge=1)
    name: str = Field(min_length=1, max_length=80)


class CaptionLook(SchemaV1):
    x: int = Field(default=50, strict=True, ge=10, le=90)
    y: int = Field(default=79, strict=True, ge=10, le=90)
    size: int = Field(default=42, strict=True, ge=18, le=86)
    colour: Colour = "#FFFFFF"
    bold: StrictBool = True
    outline: int = Field(default=2, strict=True, ge=0, le=8)


class EditRecipe(SchemaV1):
    """V1 overlays a registered template. Omitted options follow intensity."""

    intensity: Intensity = "balanced"
    beat_sync: StrictBool | None = None
    transitions: (
        Literal["context", "off", "crossfade", "wipe", "scale", "fade_through_colour"]
        | None
    ) = None
    speed: Literal["off", "auto", "slow_motion"] | None = None
    zoom: float | None = Field(default=None, strict=True, ge=1, le=1.5)
    shake: float | None = Field(default=None, strict=True, ge=0, le=1)
    tracking: Literal["template", "auto", "face", "action", "center"] | None = None
    stabilize: StrictBool | None = None
    grade: ColorPreset | None = None
    typography: Literal["template", "fade", "pop", "slide", "reveal"] | None = None
    sound_effects: StrictBool | None = None
    music_id: UUID | None = None
    ducking: StrictBool = True
    background: Literal["template", "blur", "fill", "crop"] = "template"

    origin: LibraryOrigin | None = Field(default=None, exclude_if=lambda v: v is None)
    shot_interval_ms: int | None = Field(
        default=None, strict=True, ge=900, le=30000, exclude_if=lambda v: v is None
    )
    caption: CaptionLook | None = Field(default=None, exclude_if=lambda v: v is None)
    effect: (
        Literal["vignette", "film-grain", "glow", "diffusion", "letterbox"] | None
    ) = Field(default=None, exclude_if=lambda v: v is None)
    normalize: StrictBool | None = Field(default=None, exclude_if=lambda v: v is None)

    def resolve(self):
        minimal = self.intensity == "minimal"
        cinematic = self.intensity == "cinematic"
        defaults = dict(
            beat_sync=not minimal,
            transitions="off" if minimal else "context",
            speed="off" if minimal else "slow_motion" if cinematic else "auto",
            zoom={
                "minimal": 1,
                "balanced": 1.10,
                "aggressive": 1.23,
                "cinematic": 1.07,
            }[self.intensity],
            shake={"minimal": 0, "balanced": 0.18, "aggressive": 0.62, "cinematic": 0}[
                self.intensity
            ],
            tracking="template" if minimal else "auto",
            stabilize=cinematic,
            grade="cinematic" if cinematic else None,
            typography={
                "minimal": "fade",
                "balanced": "pop",
                "aggressive": "slide",
                "cinematic": "fade",
            }[self.intensity],
            sound_effects=self.intensity in ("balanced", "aggressive"),
        )
        return self.model_copy(
            update={k: v for k, v in defaults.items() if getattr(self, k) is None}
        )


class SpeedRamp(SchemaV1):
    clip_id: UUID
    center_us: Timestamp
    strength: float = Field(gt=0, le=1, allow_inf_nan=False)
    # A symmetric warp returns to the source clock at the peak and both edges.
    step_us: int = Field(default=200_000, strict=True, ge=100_000, le=400_000)

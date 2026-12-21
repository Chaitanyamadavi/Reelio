"""Portable, declarative editing instructions. All times are integer microseconds."""

from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool

from .schema import SchemaV1, Timestamp
from .visual_models import ColorPreset

Intensity = Literal["minimal", "balanced", "aggressive", "cinematic"]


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

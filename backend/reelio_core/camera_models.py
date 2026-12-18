from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, model_validator

from .schema import Duration, SchemaV1, Timestamp

Aspect = Literal["16:9", "9:16", "1:1", "4:5"]
Framing = Literal["fit", "center", "face", "subject", "manual", "split"]
Ease = Literal["linear", "ease_in", "ease_out", "ease_in_out"]
Unit = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Zoom = Annotated[float, Field(ge=1, le=3, allow_inf_nan=False)]
Angle = Annotated[float, Field(ge=-12, le=12, allow_inf_nan=False)]
Margin = Annotated[float, Field(ge=0, le=0.25, allow_inf_nan=False)]
Preset = Literal[
    "clean-talking-head",
    "dynamic-podcast",
    "cinematic-push-in",
    "beat-synced-montage",
    "vertical-shorts",
    "product-focus",
    "minimal-documentary",
]
Primitive = Literal[
    "punch-in",
    "punch-out",
    "slow-zoom",
    "horizontal-pan",
    "vertical-pan",
    "focus-shift",
    "ken-burns",
    "impact-shake",
    "return",
]


class Region(SchemaV1):
    x: Unit = 0
    y: Unit = 0
    width: Annotated[float, Field(ge=0.05, le=1, allow_inf_nan=False)] = 1
    height: Annotated[float, Field(ge=0.05, le=1, allow_inf_nan=False)] = 1

    @model_validator(mode="after")
    def inside_frame(self):
        if self.x + self.width > 1.000001 or self.y + self.height > 1.000001:
            raise ValueError("The crop region must fit inside the source picture.")
        return self


class Transform(SchemaV1):
    x: Unit = 0.5
    y: Unit = 0.5
    zoom: Zoom = 1
    rotation: Angle = 0


class CameraKeyframe(Transform):
    offset_us: Timestamp
    easing: Ease = "ease_in_out"


class TrackingSettings(SchemaV1):
    analysis_id: UUID
    subject_id: int = Field(strict=True, ge=1, le=64)
    confidence: Unit = 0.45
    smoothing: Unit = 0.7


class CameraEffect(SchemaV1):
    id: UUID = Field(default_factory=uuid4)
    clip_id: UUID
    start_us: Timestamp
    end_us: Duration
    framing: Framing = "center"
    region: Region = Field(default_factory=Region)
    transform: Transform = Field(default_factory=Transform)
    anchor_x: Unit = 0.5
    anchor_y: Unit = 0.5
    safe_margin: Margin = 0.1
    keyframes: Annotated[tuple[CameraKeyframe, ...], Field(max_length=96)] = ()
    tracking: TrackingSettings | None = None

    @model_validator(mode="after")
    def validate_time(self):
        if self.end_us <= self.start_us:
            raise ValueError("Camera end time must follow start time.")
        offsets = [frame.offset_us for frame in self.keyframes]
        if sorted(set(offsets)) != offsets or any(
            value > self.end_us - self.start_us for value in offsets
        ):
            raise ValueError(
                "Camera keyframes must be ordered, unique and within the effect."
            )
        return self


class Showcase(SchemaV1):
    artwork_id: UUID | None = None
    still_us: Timestamp = 0
    dim: Unit = 0.48
    window: Annotated[float, Field(ge=0.5, le=1)] = 0.94
    channel: Annotated[
        str, Field(min_length=1, max_length=32, pattern=r"^[^\x00-\x1f]+$")
    ]
    handle: Annotated[str, Field(max_length=26, pattern=r"^[^\x00-\x1f]*$")] = ""
    headline: Annotated[str, Field(max_length=52, pattern=r"^[^\x00-\x1f]*$")] = ""
    avatar_id: UUID | None = None


class OutputLayout(SchemaV1):
    showcase: Showcase | None = None
    facecam_id: UUID | None = None
    framing: Literal["timeline", "fit", "fill", "split"] = "timeline"
    x: Unit = 0.5
    y: Unit = 0.5
    caption_y: Annotated[int, Field(strict=True, ge=15, le=95)] | None = None

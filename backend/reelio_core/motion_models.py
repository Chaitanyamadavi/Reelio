from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, StringConstraints, model_validator

from .schema import Colour, Duration, SchemaV1, Timestamp

MotionKind = Literal[
    "animated_text",
    "lower_third",
    "title_card",
    "rectangle",
    "circle",
    "callout",
    "counter",
    "progress_bar",
    "bar_chart",
    "image_overlay",
    "browser_window",
]
Easing = Literal["linear", "ease_in", "ease_out", "ease_in_out"]
Direction = Literal["left", "right", "up", "down"]
Primitive = Literal[
    "fade_in",
    "fade_out",
    "slide",
    "scale",
    "rotation",
    "bounce",
    "spring",
    "reveal",
    "pop_in",
    "mask_reveal",
]
TransitionKind = Literal[
    "crossfade", "slide", "wipe", "fade_through_colour", "scale", "iris"
]
Property = Literal["x", "y", "scale", "rotation", "opacity"]
MotionText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=280)]
Percent = Annotated[float, Field(strict=True, ge=0, le=100)]
Position = Annotated[float, Field(strict=True, ge=-200, le=300)]
Dimension = Annotated[float, Field(strict=True, ge=1, le=200)]
Scale = Annotated[float, Field(strict=True, ge=0.01, le=10)]
Rotation = Annotated[float, Field(strict=True, ge=-3600, le=3600)]
Opacity = Annotated[float, Field(strict=True, ge=0, le=1)]
Value = Annotated[float, Field(strict=True, ge=-1_000_000, le=1_000_000)]
BOUNDS = {
    "x": (-200, 300),
    "y": (-200, 300),
    "scale": (0.01, 10),
    "rotation": (-3600, 3600),
    "opacity": (0, 1),
}


class Transform(SchemaV1):
    x: Position = 50
    y: Position = 50
    width: Dimension = 70
    height: Dimension = 25
    anchor_x: Percent = 50
    anchor_y: Percent = 50
    scale: Scale = 1
    rotation: Rotation = 0
    opacity: Opacity = 1


class ChartBar(SchemaV1):
    label: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=24)
    ]
    value: Annotated[float, Field(strict=True, ge=0, le=1_000_000)]


class MotionProperties(SchemaV1):
    text: MotionText = ""
    subtitle: MotionText = ""
    colour: Colour = "#FFFFFF"
    background: Colour = "#19233B"
    accent: Colour = "#72E6BB"
    font_family: Annotated[str, StringConstraints(min_length=1, max_length=80)] = (
        "DejaVu Sans"
    )
    font_size: Annotated[int, Field(strict=True, ge=8, le=180)] = 54
    font_weight: Literal["normal", "bold"] = "bold"
    image_asset_id: UUID | None = None
    from_value: Value = 0
    to_value: Value = 100
    progress: Percent = 100
    bars: Annotated[tuple[ChartBar, ...], Field(max_length=12)] = ()

    @model_validator(mode="after")
    def validate_strings(self) -> "MotionProperties":
        if any(
            not (character.isalnum() or character in " _-")
            for character in self.font_family
        ):
            raise ValueError("Use a font family name without punctuation or paths.")
        if any(
            ord(character) < 32 and character != "\n"
            for character in self.text + self.subtitle
        ):
            raise ValueError("Motion text contains unsupported control characters.")
        return self


class Keyframe(SchemaV1):
    property: Property
    offset_us: Timestamp
    value: Value
    easing: Easing = "linear"

    @model_validator(mode="after")
    def validate_value(self) -> "Keyframe":
        minimum, maximum = BOUNDS[self.property]
        if not minimum <= self.value <= maximum:
            raise ValueError(
                f"The {self.property} keyframe value must be between {minimum} and {maximum}."
            )
        return self


class Animation(SchemaV1):
    kind: Primitive
    duration_us: Duration
    edge: Literal["start", "end"] = "start"
    delay_us: Timestamp = 0
    easing: Easing = "ease_out"
    direction: Direction = "left"
    amount: Annotated[float, Field(strict=True, ge=0, le=360)] = 20


class MotionElement(SchemaV1):
    id: UUID = Field(default_factory=uuid4)
    kind: MotionKind
    start_us: Timestamp
    end_us: Duration
    transform: Transform = Field(default_factory=Transform)
    layer: Annotated[int, Field(strict=True, ge=-100, le=100)] = 0
    properties: MotionProperties = Field(default_factory=MotionProperties)
    keyframes: Annotated[tuple[Keyframe, ...], Field(max_length=96)] = ()
    animations: Annotated[tuple[Animation, ...], Field(max_length=4)] = ()

    @model_validator(mode="after")
    def validate_element(self) -> "MotionElement":
        duration = self.end_us - self.start_us
        if duration <= 0:
            raise ValueError("Motion end must be later than its start.")
        if (
            self.kind
            in {
                "animated_text",
                "lower_third",
                "title_card",
                "callout",
                "browser_window",
            }
            and not self.properties.text
        ):
            raise ValueError("This motion component requires text.")
        if (self.kind == "image_overlay") != (
            self.properties.image_asset_id is not None
        ):
            raise ValueError(
                "Only an image overlay accepts an image asset, and it requires one."
            )
        if self.kind == "bar_chart" and not self.properties.bars:
            raise ValueError("A bar chart requires at least one bar.")
        coordinates = {(frame.property, frame.offset_us) for frame in self.keyframes}
        if len(coordinates) != len(self.keyframes):
            raise ValueError("A property cannot have duplicate keyframe timestamps.")
        if any(frame.offset_us > duration for frame in self.keyframes):
            raise ValueError("Keyframes must fall within the element.")
        if any(
            animation.duration_us + animation.delay_us > duration
            for animation in self.animations
        ):
            raise ValueError("Animations must fit within the element.")
        return self


class MotionPatch(SchemaV1):
    kind: MotionKind | None = None
    start_us: Timestamp | None = None
    end_us: Duration | None = None
    transform: Transform | None = None
    layer: Annotated[int, Field(strict=True, ge=-100, le=100)] | None = None
    properties: MotionProperties | None = None
    animations: Annotated[tuple[Animation, ...], Field(max_length=4)] | None = None


class TransitionInput(SchemaV1):
    from_clip_id: UUID
    to_clip_id: UUID
    kind: TransitionKind = "crossfade"
    duration_us: Annotated[int, Field(strict=True, ge=2, le=3_000_000)]
    direction: Direction = "left"
    colour: Colour = "#000000"


class Transition(TransitionInput):
    id: UUID = Field(default_factory=uuid4)

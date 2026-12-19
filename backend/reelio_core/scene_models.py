from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, StringConstraints, model_validator

from .audio_models import AudioRole, Gain
from .camera_models import Aspect
from .motion_models import Keyframe, MotionElement, MotionProperties, Transform
from .schema import MAX_TIMESTAMP_US, Colour, Duration, SchemaV1, Timestamp

Label = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
Copy = Annotated[str, StringConstraints(max_length=2000)]
Edge = Annotated[int, Field(strict=True, ge=64, le=3840)]
Unit = Annotated[float, Field(ge=0, le=1)]
Radius = Annotated[int, Field(strict=True, ge=0, le=200)]
Font = Annotated[str, StringConstraints(pattern=r"^[\w -]{1,80}$")]
LayerKind = Literal[
    "text",
    "image",
    "video",
    "shape",
    "gradient",
    "motion",
    "device",
    "browser",
    "audio",
]
Device = Literal["browser", "laptop", "phone", "tablet", "window"]
Template = Literal[
    "hero-introduction",
    "product-reveal",
    "feature-highlight",
    "browser-walkthrough",
    "before-and-after",
    "testimonial",
    "statistics-showcase",
    "pricing-introduction",
    "device-showcase",
    "call-to-action",
    "logo-reveal",
    "outro",
]
SceneSkill = Literal["website-showcase", "saas-product-launch", "animated-explainer"]


class Background(SchemaV1):
    colour: Colour | None = None
    gradient_to: Colour | None = None
    brand_gradient: Literal["primary", "secondary", "accent"] | None = None
    angle: Annotated[int, Field(ge=0, le=360)] = 135
    transparent: bool = False


class Brand(SchemaV1):
    primary: Colour = "#5654CC"
    secondary: Colour = "#292653"
    accent: Colour = "#74EDD2"
    background: Colour = "#111123"
    text: Colour = "#FFFFFF"
    logo_asset_id: UUID | None = None
    font_family: Font = "DejaVu Sans"
    radius: Radius = 24
    shadow: Literal["none", "soft", "strong"] = "soft"


class Insets(SchemaV1):
    top: Unit = 0
    right: Unit = 0
    bottom: Unit = 0
    left: Unit = 0

    @model_validator(mode="after")
    def visible(self):
        if self.top + self.bottom >= 1 or self.left + self.right >= 1:
            raise ValueError("Clipping must leave a visible area.")
        return self


class Layer(SchemaV1):
    id: UUID = Field(default_factory=uuid4)
    name: Label = "Layer"
    kind: LayerKind
    transform: Transform = Field(default_factory=Transform)
    keyframes: Annotated[tuple[Keyframe, ...], Field(max_length=96)] = ()
    clip: Insets | None = None
    group: Label | None = None
    start_us: Timestamp = 0
    end_us: Duration | None = None
    asset_id: UUID | None = None
    source_start_us: Timestamp = 0
    source_end_us: Duration | None = None
    fit: Literal["contain", "cover", "fill"] = "contain"
    text: Copy = ""
    text_style: MotionProperties | None = None
    font_size: Annotated[int, Field(strict=True, ge=8, le=180)] | None = None
    motion: MotionElement | None = None
    colour: Colour | None = None
    brand_colour: Literal["primary", "secondary", "accent"] | None = None
    gradient_to: Colour | None = None
    radius: Radius | None = None
    shape: Literal["rectangle", "ellipse"] = "rectangle"
    device: Device = "browser"
    perspective: Annotated[float, Field(ge=-35, le=35)] = 0
    border: Colour | None = None
    shadow: Literal["none", "soft", "strong"] | None = None
    audio_role: AudioRole = "effects"
    gain_db: Gain = 0

    @model_validator(mode="after")
    def validate_layer(self):
        if (
            self.kind in {"image", "video", "browser", "audio"}
            and self.asset_id is None
        ):
            raise ValueError("This layer requires an imported project asset.")
        if self.asset_id is not None and self.kind not in {
            "image",
            "video",
            "browser",
            "device",
            "audio",
        }:
            raise ValueError("This layer type does not accept an asset.")
        if (self.kind == "motion") != (self.motion is not None):
            raise ValueError(
                "A motion layer requires an existing Motion Engine element."
            )
        if self.end_us is not None and self.end_us <= self.start_us:
            raise ValueError("Layer end must be later than layer start.")
        if (
            self.source_end_us is not None
            and self.source_end_us <= self.source_start_us
        ):
            raise ValueError("Source end must be later than source start.")
        keys = {(frame.property, frame.offset_us) for frame in self.keyframes}
        if len(keys) != len(self.keyframes):
            raise ValueError("Keyframe offsets must be unique per property.")
        return self


class SceneTransition(SchemaV1):
    kind: Literal["crossfade", "fade", "slide", "wipe"] = "crossfade"
    duration_us: Annotated[int, Field(strict=True, ge=1, le=3_000_000)] = 350_000


class Scene(SchemaV1):
    title_animation: Literal["none", "fade", "slide"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    id: UUID = Field(default_factory=uuid4)
    name: Label = "Scene"
    start_us: Timestamp = 0
    duration_us: Duration = 3_000_000
    # A split changes the visible window while retaining the authored local clock.
    content_offset_us: Timestamp = 0
    content_duration_us: Duration | None = None
    width: Edge = 1920
    height: Edge = 1080
    background: Background = Field(default_factory=Background)
    brand: Brand | None = None
    layers: Annotated[tuple[Layer, ...], Field(max_length=32)] = ()
    transition: SceneTransition | None = None

    @property
    def end_us(self) -> int:
        return self.start_us + self.duration_us

    @model_validator(mode="after")
    def validate_scene(self):
        extent = self.content_duration_us or self.duration_us
        if (
            self.end_us > MAX_TIMESTAMP_US
            or self.content_offset_us + self.duration_us > extent
        ):
            raise ValueError("Scene timing exceeds its supported range.")
        if len({layer.id for layer in self.layers}) != len(self.layers):
            raise ValueError("Layer IDs must be unique within a scene.")
        if self.transition and self.transition.duration_us > self.duration_us:
            raise ValueError("The entrance transition must fit inside the scene.")
        for layer in self.layers:
            end = layer.end_us or extent
            if not layer.start_us < end <= extent or any(
                key.offset_us > end - layer.start_us for key in layer.keyframes
            ):
                raise ValueError(
                    "Layer timing and keyframes must fit within the scene content."
                )
        return self


class TemplateOptions(SchemaV1):
    title: Copy = ""
    subtitle: Copy = ""
    detail: Copy = ""
    assets: Annotated[tuple[UUID, ...], Field(max_length=2)] = ()
    duration_us: Duration = 4_000_000
    intensity: Unit = 0.65
    brand: Brand | None = None


class BoardScene(SchemaV1):
    tool: Literal["FFmpeg", "Remotion"] = Field(
        default="Remotion", exclude_if=lambda v: v == "Remotion"
    )
    template: Template
    description: Copy = ""
    required_assets: Annotated[tuple[Label, ...], Field(max_length=12)] = ()
    narration: Copy = ""
    audio_cue: Copy = ""
    audio_asset_id: UUID | None = None
    transition: SceneTransition | None = None
    options: TemplateOptions = Field(default_factory=TemplateOptions)


class Storyboard(SchemaV1):
    objective: Copy = ""
    target_duration_us: Duration
    aspect_ratio: Aspect = "16:9"
    scenes: Annotated[tuple[BoardScene, ...], Field(min_length=1, max_length=30)]

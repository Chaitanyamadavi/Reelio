from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, StringConstraints, model_validator

from reelio_core.audio_models import Enhancement
from reelio_core.camera_models import Aspect
from reelio_core.models import FrameRate, MediaAsset, Name, Resolution, TextStyle
from reelio_core.scene_models import Brand, Template
from reelio_core.schema import Colour, SchemaV1, Timestamp
from reelio_render.control import Mode

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Objective = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]
Unit = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Runtime = Annotated[int, Field(strict=True, ge=500_000, le=900_000_000)]
Status = Literal[
    "draft",
    "queued",
    "running",
    "approval",
    "cancelled",
    "failed",
    "interrupted",
    "succeeded",
    "finalized",
]
Workflow = Literal[
    "podcast-shorts",
    "reference-guided",
    "website-product-launch",
    "branded-content",
    "talking-head",
    "animated-explainer",
    "prompt-to-scene",
]


class Moment(SchemaV1):
    asset_id: UUID
    start_us: Timestamp
    end_us: Timestamp
    label: ShortText = ""

    @model_validator(mode="after")
    def ordered(self):
        if self.end_us <= self.start_us:
            raise ValueError("A moment must end after it begins.")
        return self


class Format(SchemaV1):
    platform: Literal[
        "custom", "youtube", "youtube-shorts", "tiktok", "reels", "presentation"
    ] = "custom"
    aspect: Aspect = "16:9"
    resolution: Resolution | None = None
    frame_rate: FrameRate = Field(
        default_factory=lambda: FrameRate(numerator=30, denominator=1)
    )

    @model_validator(mode="after")
    def feasible(self):
        if not 1 <= self.frame_rate.numerator / self.frame_rate.denominator <= 120:
            raise ValueError("Choose a frame rate from 1 to 120 fps.")
        if self.resolution:
            w, h = self.resolution.width, self.resolution.height
            a, b = map(int, self.aspect.split(":"))
            if (
                w % 2
                or h % 2
                or max(w, h) > 3840
                or w * h > 8_294_400
                or w * b != h * a
            ):
                raise ValueError(
                    "Choose even output dimensions matching the aspect ratio within the 4K render budget."
                )
        return self


class CreativeBrief(SchemaV1):
    objective: Objective
    sources: Annotated[tuple[UUID, ...], Field(max_length=32)] = ()
    references: Annotated[tuple[UUID, ...], Field(max_length=12)] = ()
    audience: ShortText = ""
    content: Literal[
        "podcast",
        "interview",
        "product",
        "education",
        "talking-head",
        "gaming",
        "general",
    ] = "general"
    tone: ShortText = ""
    format: Format = Field(default_factory=Format)
    duration_us: Runtime = 20_000_000
    pace: Literal["measured", "balanced", "quick"] = "balanced"
    intensity: Unit = 0.35
    captions: TextStyle | None = None
    camera: Literal["fit", "center", "stable-push"] = "fit"
    audio: Enhancement = Field(default_factory=Enhancement)
    visuals: Literal[
        "off", "natural", "soft-portrait", "cinematic", "clean-product"
    ] = "off"
    motion: Unit = 0
    brand: Brand | None = None
    required: Annotated[tuple[Moment, ...], Field(max_length=24)] = ()
    excluded: Annotated[tuple[Moment, ...], Field(max_length=24)] = ()
    constraints: Annotated[tuple[ShortText, ...], Field(max_length=16)] = ()

    @model_validator(mode="after")
    def roles(self):
        sources, references = set(self.sources), set(self.references)
        if (
            len(sources) != len(self.sources)
            or len(references) != len(self.references)
            or sources & references
        ):
            raise ValueError(
                "Assign each asset to one role, either source or reference."
            )
        if any(
            item.asset_id not in sources for item in (*self.required, *self.excluded)
        ):
            raise ValueError(
                "Required and excluded moments must belong to source assets."
            )
        if any(
            a.asset_id == b.asset_id and a.start_us < b.end_us and b.start_us < a.end_us
            for a in self.required
            for b in self.excluded
        ):
            raise ValueError("Required and excluded source moments cannot overlap.")
        return self


class ReferenceRequest(SchemaV1):
    asset_id: UUID
    start_us: Timestamp = 0
    sample_us: Annotated[int, Field(strict=True, ge=1_000_000, le=120_000_000)] = (
        60_000_000
    )
    mode: Mode = "eco"
    transcript_id: UUID | None = None


class ReferenceMetrics(SchemaV1):
    aspect: str
    duration_us: Timestamp
    sampled_us: Timestamp
    cadence_fps: float
    frames: int
    cuts: tuple[Timestamp, ...]
    shots_us: tuple[Timestamp, ...]
    average_shot_us: Timestamp
    median_shot_us: Timestamp | None = None
    cuts_per_minute: float
    movement: Unit
    camera_shift: Unit | None = None
    zoom_events: int | None = None
    colours: tuple[Colour, ...]
    contrast: Unit
    saturation: Unit
    audio_rms_dbfs: float | None = None
    audio_peak_dbfs: float | None = None
    silence: Unit | None = None
    audio_activity: Unit | None = None
    words_per_minute: float | None = None
    dialogue: Unit | None = None
    music: Unit | None = None
    beat_cut_matches: int | None = None
    sampled_beat_candidates: int = 0


class Reference(SchemaV1):
    id: UUID
    request: ReferenceRequest
    status: Literal[
        "queued", "running", "succeeded", "failed", "cancelled", "interrupted"
    ] = "queued"
    stage: str = "Queued"
    error: ShortText | None = None
    metrics: ReferenceMetrics | None = None
    notes: tuple[str, ...] = ()
    wall_s: float = 0
    cached: bool = False


class Profile(SchemaV1):
    id: UUID = Field(default_factory=uuid4)
    revision: Timestamp = 0
    name: Name = "Editing style"
    average_shot_us: Runtime = 4_000_000
    cut_aggressiveness: Unit = 0.25
    captions: TextStyle | None = None
    caption_density: Literal["sparse", "balanced", "dense"] | None = None
    palette: Annotated[tuple[Colour, ...], Field(max_length=8)] = ()
    contrast: Annotated[float, Field(ge=-1, le=1)] = 0
    saturation: Annotated[float, Field(ge=-1, le=1)] = 0
    camera: Unit = 0
    zoom_per_minute: Annotated[float, Field(ge=0, le=120)] | None = None
    motion: Unit = 0
    audio: Enhancement = Field(default_factory=Enhancement)
    duck_music: bool = False
    target_rms_dbfs: Annotated[float, Field(ge=-65, le=0)] | None = None
    transitions: Literal["cuts", "crossfade", "unobserved"] = "cuts"
    background: Literal["off", "blur"] = "off"
    layout: Template | None = None
    opening: Template | None = None
    closing: Template | None = None
    provenance: Literal["manual", "reference", "imported"] = "manual"
    reference_id: UUID | None = None
    reference_project_id: UUID | None = None
    confidence: dict[
        Literal["pacing", "camera", "palette", "audio", "speech", "transitions"], Unit
    ] = Field(default_factory=dict)
    notes: ShortText = ""


class Compatibility(SchemaV1):
    supported: tuple[str, ...]
    approximated: tuple[str, ...]
    unsupported: tuple[str, ...]


class Finding(SchemaV1):
    level: Literal["info", "warning", "error"]
    check: str
    message: str


class Frame(SchemaV1):
    index: int
    time_us: Timestamp


class Report(SchemaV1):
    id: UUID
    revision: Timestamp
    resolution: Resolution
    frame_rate: str
    frames: int | None
    duration_us: Timestamp
    audio_duration_us: Timestamp | None = None
    audio_offset_us: int | None = None
    audio_peak_dbfs: float | None = None
    audio_rms_dbfs: float | None = None
    colours: tuple[Colour, ...] = ()
    clipped_samples: int = 0
    silence_fraction: Unit | None = None
    sampled_frames: int = 0
    black_frames: int = 0
    findings: tuple[Finding, ...] = ()
    frames_available: tuple[Frame, ...] = ()
    wall_s: float = 0


class Render(SchemaV1):
    id: UUID
    project_id: UUID
    revision: Timestamp
    preview: bool
    mode: Mode
    expected: Format
    expected_duration_us: Timestamp | None = None
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"] = "queued"
    report: Report | None = None
    authored_average_shot_us: Timestamp | None = None
    input_key: str | None = None
    output_key: tuple[int, ...] | None = None
    cached: bool = False
    findings: tuple[Finding, ...] = ()
    error: ShortText | None = None


class StyleComparison(SchemaV1):
    render_id: UUID
    reference_id: UUID
    reference_average_shot_us: Timestamp
    authored_average_shot_us: Timestamp | None
    reference_audio_rms_dbfs: float | None
    render_audio_rms_dbfs: float | None
    reference_colours: tuple[Colour, ...]
    render_colours: tuple[Colour, ...]
    compatibility: Compatibility


class Feedback(SchemaV1):
    text: Objective
    preview_id: UUID | None = None
    category: Literal[
        "pacing", "captions", "camera", "motion", "audio", "visual", "scene", "general"
    ] = "general"


class ContextAsset(SchemaV1):
    id: UUID
    filename: str
    kind: str
    duration_us: int | None
    has_audio: bool
    resolution: Resolution | None = None
    role: Literal["source", "reference", "available"]

    @classmethod
    def from_asset(cls, asset: MediaAsset, brief):
        role = (
            "source"
            if asset.id in brief.sources
            else "reference"
            if asset.id in brief.references
            else "available"
        )
        return cls(
            id=asset.id,
            filename=asset.filename,
            kind=asset.kind,
            duration_us=asset.duration_us,
            has_audio=asset.has_audio,
            resolution=asset.resolution,
            role=role,
        )


class ProjectContext(SchemaV1):
    project_id: UUID
    name: Name
    revision: Timestamp
    session_revision: Timestamp
    assets: tuple[ContextAsset, ...]
    total_assets: int
    next_offset: int | None = None
    counts: dict[str, int]
    applicable_skills: tuple[Workflow, ...]
    reference_results: tuple[UUID, ...]
    clipping_jobs: tuple[UUID, ...]
    plan_version: int | None
    plan_status: Status
    stage: str | None
    profile: UUID | None
    warnings: tuple[str, ...] = ()

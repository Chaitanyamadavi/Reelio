from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, StringConstraints, model_validator

from reelio_core.camera_models import Canvas, OutputLayout, Showcase
from reelio_core.models import Name, TimedText
from reelio_core.recipe import EditRecipe
from reelio_core.scene_models import Brand
from reelio_core.schema import Duration, SchemaV1, Timestamp
from reelio_core.typography import Preset as CaptionPreset
from reelio_core.visual_models import ColorPreset, VideoBackground, VisualPreset
from reelio_render.control import Mode
from reelio_transcribe.models import TranscriptionOptions

Content = Literal["podcast", "interview", "gaming", "education", "product"]
Status = Literal["queued", "running", "succeeded", "failed", "cancelled", "interrupted"]
Unit = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Copy = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Topic = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
]
Scores = Literal[
    "hook",
    "clarity",
    "context",
    "density",
    "audio",
    "visual",
    "topic",
    "duration",
    "chat",
]
StyleName = Literal[
    "clean-podcast",
    "dynamic-podcast",
    "gaming-highlights",
    "educational-short",
    "interview-highlights",
    "cinematic-story",
    "minimal-talking-head",
    "product-highlights",
    "kinetic-caption-reel",
    "creator-process-reel",
    "rapid-product-reel",
    "micro-story-reel",
    "recap-montage",
]


class TranscriptInput(SchemaV1):
    asset_id: UUID
    cues: Annotated[tuple[TimedText, ...], Field(max_length=50_000)]


class ChatEvent(SchemaV1):
    time_us: Timestamp
    count: Annotated[int, Field(strict=True, ge=1, le=10_000)] = 1


class ChatInput(SchemaV1):
    asset_id: UUID
    events: Annotated[tuple[ChatEvent, ...], Field(max_length=50_000)]


class Segment(SchemaV1):
    asset_id: UUID
    cue: TimedText
    question: bool = False
    answer_likely: bool = False
    topic_boundary: bool = False
    paragraph: int = 0
    pause_before_us: Timestamp = 0
    fillers: tuple[Timestamp, ...] = ()


class SegmentPage(SchemaV1):
    items: tuple[Segment, ...]
    next_offset: int | None = None


class SegmentMark(SchemaV1):
    asset_id: UUID
    time_us: Timestamp


class AnalysisRequest(SchemaV1):
    asset_ids: Annotated[tuple[UUID, ...], Field(min_length=1, max_length=24)]
    content: Content = "podcast"
    mode: Mode = "eco"
    # Never download model weights unless the caller supplies the existing consent flag.
    speech: Literal["local", "provided", "none", "auto"] = "local"
    transcription: TranscriptionOptions = Field(default_factory=TranscriptionOptions)
    faces: bool = False
    request_id: UUID | None = None

    @model_validator(mode="after")
    def unique_sources(self):
        if self.speech == "auto" and self.transcription.allow_download:
            raise ValueError("Automatic analysis only uses local models.")
        if len(set(self.asset_ids)) != len(self.asset_ids):
            raise ValueError("Choose each recording segment once.")
        return self


class AnalysisStatus(SchemaV1):
    id: UUID
    project_id: UUID
    status: Status = "queued"
    stage: str = "Preparing analysis"
    progress: int = 0
    total_chunks: int
    completed_chunks: int = 0
    duration_us: Duration
    candidate_revision: Timestamp = 0
    error: str | None = None
    elapsed_s: float = 0
    transcription_s: float = 0
    reused_chunks: int = 0
    reused_transcript: bool = False
    speech_unavailable: bool = False
    voice_version: int = 0
    picture_version: int = 0
    sampled_faces: bool = False


class VoiceSample(SchemaV1):
    voiced_ms: Annotated[int, Field(gt=0, le=1000)]
    level_db: Annotated[float, Field(allow_inf_nan=False)]
    pitch_hz: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    pitch_span_st: Annotated[float, Field(ge=0, allow_inf_nan=False)]
    modulation_db: Annotated[float, Field(ge=0, allow_inf_nan=False)]


class Signal(SchemaV1):
    start_us: Timestamp
    end_us: Duration
    activity: Unit = 0
    audio: Unit = 0
    visual: Unit = 0
    reveal: Unit = 0
    expression: Unit = 0
    impact: Unit = 0
    signature: str = ""
    action_x: Unit | None = None
    action_y: Unit | None = None
    peaks: int = 0
    transients: int = 0
    voice: VoiceSample | None = None
    cuts: int = 0
    faces: int = 0
    face_x: Unit | None = None
    face_y: Unit | None = None


class MediaSummary(SchemaV1):
    asset_id: UUID
    duration_us: Duration
    analyzed_us: Timestamp = 0
    chunks: int = 0
    transcript_segments: int = 0
    audio_activity_us: Timestamp = 0
    audio_peaks: int = 0
    transients: int = 0
    scene_change_samples: int = 0
    face_samples: int = 0
    chat_events: int = 0
    visual_activity_mean: Unit = 0


class CandidateRequest(SchemaV1):
    revision: Timestamp
    duration_us: Annotated[int, Field(strict=True, ge=3_000_000, le=180_000_000)] = (
        30_000_000
    )
    limit: Annotated[int, Field(strict=True, ge=1, le=40)] = 12
    content: Content | None = None
    topics: Annotated[tuple[Topic, ...], Field(max_length=20)] = ()
    marks: Annotated[tuple[SegmentMark, ...], Field(max_length=40)] = ()
    weights: dict[Scores, Annotated[float, Field(ge=0, le=10, allow_inf_nan=False)]] = (
        Field(default_factory=dict)
    )


class Recommendation(SchemaV1):
    source: Literal["user", "external_agent"] = "external_agent"
    rank: Annotated[int, Field(strict=True, ge=1, le=100)] | None = None
    title: Copy = ""
    hook: Copy = ""
    description: Copy = ""
    notes: Copy = ""
    style: StyleName | None = None


class ShortWindow(SchemaV1):
    min_seconds: int = Field(default=15, ge=15, le=60, strict=True)
    max_seconds: int = Field(default=60, ge=15, le=60, strict=True)

    @model_validator(mode="after")
    def ordered(self):
        if self.min_seconds > self.max_seconds:
            raise ValueError("The minimum cannot exceed the maximum duration.")
        return self


class Candidate(SchemaV1):
    window: ShortWindow | None = Field(default=None, exclude_if=lambda v: v is None)
    # Only Generate Shorts records a payoff anchor. Manual candidates keep
    # the editor's own duration policy and their existing project identity.
    moment_us: Timestamp | None = Field(default=None, exclude_if=lambda v: v is None)
    lower_confidence: bool = Field(default=False, exclude_if=lambda v: not v)
    id: UUID = Field(default_factory=uuid4)
    asset_id: UUID
    start_us: Timestamp
    end_us: Duration
    score: Unit
    components: dict[
        Scores | Literal["voice_impact", "opening", "action", "payoff", "thought"], Unit
    ]
    explanations: tuple[str, ...]
    excerpt: Copy = ""
    selected: bool = False
    origin: Literal["heuristic", "custom"] = "heuristic"
    recommendation: Recommendation | None = None


class Candidates(SchemaV1):
    revision: Timestamp
    items: tuple[Candidate, ...]
    next_offset: int | None = None


class BoundaryEdit(SchemaV1):
    revision: Timestamp
    start_us: Timestamp
    end_us: Duration
    recommendation: Recommendation | None = None


class NewCandidate(BoundaryEdit):
    asset_id: UUID
    id: UUID = Field(default_factory=uuid4)


class Selection(SchemaV1):
    revision: Timestamp
    ids: Annotated[tuple[UUID, ...], Field(max_length=60)]


class RankItem(SchemaV1):
    id: UUID
    recommendation: Recommendation


class RankRequest(SchemaV1):
    revision: Timestamp
    recommendations: Annotated[tuple[RankItem, ...], Field(min_length=1, max_length=60)]


class Style(SchemaV1):
    name: Name
    target_duration_us: Annotated[
        int, Field(strict=True, ge=3_000_000, le=180_000_000)
    ] = 30_000_000
    captions: CaptionPreset | None = "podcast"
    caption_y: Annotated[int, Field(strict=True, ge=55, le=88)] = 79
    cut: Literal["off", "edges", "pauses", "fillers", "shots", "balanced", "brisk"] = (
        "edges"
    )
    camera: Literal["fit", "center", "face", "action", "auto"] = "center"
    camera_intensity: Unit = 0.1
    normalize: bool = True
    denoise: bool = False
    sound_effects: bool = False
    grade: ColorPreset | None = None
    visual_preset: VisualPreset | None = None
    background_blur: bool = False
    behind_subject: bool = False
    motion_intensity: Unit = 0.15
    opening: bool = False
    closing: bool = False
    transitions: bool = False


class Output(SchemaV1):
    target: Literal["youtube-shorts", "instagram-reels", "tiktok", "custom"] = "custom"
    width: Annotated[int, Field(strict=True, ge=144, le=2160, multiple_of=18)] = 1080
    fps: Annotated[int, Field(strict=True, ge=12, le=60)] = 30
    thumbnail: bool = False

    @property
    def height(self) -> int:
        return self.width * 16 // 9


class Produce(SchemaV1):
    canvas: Canvas | None = Field(default=None, exclude_if=lambda v: v is None)
    recipe: EditRecipe | None = Field(default=None, exclude_if=lambda v: v is None)
    crop: bool = Field(default=False, exclude_if=lambda v: not v)
    template_id: Name | None = Field(default=None, exclude_if=lambda v: v is None)
    background: VideoBackground | None = Field(
        default=None, exclude_if=lambda v: v is None
    )

    showcase: Showcase | None = None
    facecam_id: UUID | None = None
    split_screen: bool = False
    revision: Timestamp
    candidate_ids: Annotated[tuple[UUID, ...], Field(max_length=40)] = ()
    style_id: StyleName | UUID = "clean-podcast"
    style: Style | None = None
    use_recommendation_style: bool = False
    output: Output = Field(default_factory=Output)
    brand: Brand | None = None
    music_id: UUID | None = None
    beat_sync: bool = False
    image_id: UUID | None = None
    broll_ids: Annotated[tuple[UUID, ...], Field(max_length=8)] = ()
    keywords: Annotated[tuple[Topic, ...], Field(max_length=20)] = ()
    title: Copy = ""
    hook: Copy = ""
    closing: Copy = ""
    clip_name: Name | None = None


Variant = Literal["vertical", "horizontal"]


def output_layout(format: str, layout: OutputLayout | None):
    if format == "horizontal":
        return ("16:9", layout or OutputLayout(framing="fit"))
    if format == "vertical" and layout:
        return ("9:16", layout)
    return None


Review = Literal["pending", "approved", "rejected"]


class Short(SchemaV1):
    canvas: Canvas | None = Field(default=None, exclude_if=lambda v: v is None)
    recipe: EditRecipe | None = None
    beat_cuts_us: tuple[Timestamp, ...] = ()
    speed_ramps: int = 0
    template_id: Name | None = None
    background: VideoBackground | None = None
    analysis_id: UUID | None = None
    asset_id: UUID | None = None
    captioned: bool = False
    removed_us: Timestamp = 0
    proposal_revision: Timestamp | None = None
    template: Name | None = None
    moment_us: Timestamp | None = None
    minimum_us: Timestamp = 0
    footage_us: Timestamp | None = Field(default=None, exclude_if=lambda v: v is None)
    duration_us: Duration | None = None
    thumbnail_us: Timestamp | None = None
    review: Review = "pending"
    start_us: Timestamp | None = None
    end_us: Timestamp | None = None
    layouts: dict[Variant, OutputLayout] = Field(default_factory=dict)
    project_id: UUID
    candidate_id: UUID
    name: Name
    revision: Timestamp
    title: Copy = ""
    description: Copy = ""
    output: Output = Field(default_factory=Output)


class ProductionItem(SchemaV1):
    candidate_id: UUID
    short: Short | None = None
    error: str | None = None
    beat_aligned_cuts: int | None = None
    broll_placements: int | None = None
    warning: str | None = None


class Production(SchemaV1):
    items: tuple[ProductionItem, ...]


ShortFormat = Literal["vertical", "horizontal", "original"]


class ExportItem(SchemaV1):
    project_id: UUID
    revision: Timestamp
    name: Name | None = None
    thumbnail: bool = False
    format: ShortFormat = Field(
        default="vertical", exclude_if=lambda v: v == "vertical"
    )


class BatchRequest(SchemaV1):
    items: Annotated[tuple[ExportItem, ...], Field(min_length=1, max_length=40)]
    mode: Mode = "eco"
    request_id: UUID = Field(default_factory=uuid4)


class BatchItem(SchemaV1):
    minimum_us: Timestamp = 0
    project_id: UUID
    revision: Timestamp
    name: Name
    format: ShortFormat = "vertical"
    layout: OutputLayout | None = None
    thumbnail: bool = False
    status: Status = "queued"
    export_id: UUID | None = None
    stage: str | None = None
    progress: int = 0
    error: str | None = None
    thumbnail_url: str | None = None


class Batch(SchemaV1):
    id: UUID
    project_id: UUID
    mode: Mode
    items: tuple[BatchItem, ...]


class BatchPage(SchemaV1):
    items: tuple[Batch, ...]
    next_offset: int | None = None

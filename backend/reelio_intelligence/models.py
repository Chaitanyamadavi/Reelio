from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from reelio_core.models import TimedText
from reelio_core.schema import Duration, SchemaV1, Timestamp
from reelio_transcribe.models import Language, ModelName

Profile = Literal[
    "anime", "movies", "podcasts", "gaming", "sports", "live-streams", "educational"
]
Unit = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class IndexMedia(SchemaV1):
    kind: Literal["media_index"] = "media_index"
    profile: Profile = "movies"
    ocr: bool = True
    deep: bool = False


class ClipSpeech(SchemaV1):
    kind: Literal["clip_speech"] = "clip_speech"
    start_us: Timestamp
    end_us: Duration
    model: ModelName = "tiny"
    language: Language | None = None

    @model_validator(mode="after")
    def interval(self):
        if not 0 < self.end_us - self.start_us <= 120_000_000:
            raise ValueError("Select a positive interval up to two minutes.")
        return self


class MediaRequest(SchemaV1):
    asset_id: UUID
    revision: Timestamp
    request_id: UUID
    action: Annotated[IndexMedia | ClipSpeech, Field(discriminator="kind")]


class Subject(SchemaV1):
    track: int
    kind: Literal["face", "subject"]
    box: tuple[Unit, Unit, Unit, Unit]


class Moment(SchemaV1):
    start_us: Timestamp
    end_us: Duration
    scene: int
    shot: Literal["close-up", "group", "medium", "wide", "detail", "graphic"]
    motion: Unit
    saliency: tuple[Unit, Unit, Unit]
    subjects: tuple[Subject, ...]
    energy_dbfs: float | None
    silence_fraction: Unit | None
    voiced_ms: int
    text: str
    events: tuple[str, ...]
    concepts: tuple[str, ...]


class Frame(SchemaV1):
    moment: Moment
    embedding: tuple[float, ...]
    neural: str | None = None


class Clip(SchemaV1):
    asset_id: UUID
    start_us: Timestamp
    end_us: Duration
    score: float
    match_us: Timestamp | None = None
    evidence: Moment
    dialogue: str = ""


class Indexed(SchemaV1):
    kind: Literal["media_index"] = "media_index"
    asset_id: UUID
    profile: Profile
    frames: int
    scenes: int
    tracks: int
    embedding: Literal["concepts", "clip"]
    warnings: tuple[str, ...]
    highlights: tuple[Clip, ...]


class Dialogue(SchemaV1):
    kind: Literal["clip_speech"] = "clip_speech"
    asset_id: UUID
    start_us: Timestamp
    end_us: Duration
    segments: tuple[TimedText, ...]
    words_per_minute: float
    questions: int


class Search(SchemaV1):
    asset_id: UUID | None = None
    profile: Profile | None = None
    query: Annotated[str, StringConstraints(strip_whitespace=True, max_length=256)] = ""
    timeline: bool = False
    track: int | None = Field(None, ge=1)
    after_us: Timestamp = 0
    limit: int = Field(10, ge=1, le=50)

    @model_validator(mode="after")
    def scope(self):
        if (self.timeline or self.track is not None) and not self.asset_id:
            raise ValueError("Choose a video for chronological or subject search.")
        return self


class Results(SchemaV1):
    indexed: tuple[UUID, ...]
    matches: tuple[Clip, ...]
    warnings: tuple[str, ...] = ()

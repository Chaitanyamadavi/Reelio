from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, StringConstraints

from reelio_core.models import Duration, SchemaV1, TimedText, Timestamp

ModelName = Literal["tiny", "base", "small"]
Device = Literal["cpu", "cuda"]
Language = Annotated[str, StringConstraints(pattern=r"^[a-z]{2,3}$")]
MODEL_DOWNLOAD_MB: dict[ModelName, int] = {"tiny": 76, "base": 146, "small": 467}


class TranscriptionOptions(SchemaV1):
    model: ModelName = "tiny"
    language: Language | None = None
    device: Device = "cpu"
    allow_download: bool = False


class TranscriptSegment(TimedText):
    id: UUID = Field(default_factory=uuid4)


class Transcript(SchemaV1):
    id: UUID
    asset_id: UUID
    model: ModelName
    language: Language
    revision: Timestamp = 0
    duration_us: Duration
    segments: tuple[TranscriptSegment, ...]


class TranscriptPage(SchemaV1):
    id: UUID
    asset_id: UUID
    model: ModelName
    language: Language
    revision: Timestamp
    segments: tuple[TranscriptSegment, ...]
    next_offset: int | None = None

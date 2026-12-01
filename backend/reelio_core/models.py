from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

MAX_TIMESTAMP_US = 2**53 - 1
Timestamp = Annotated[int, Field(strict=True, ge=0, le=MAX_TIMESTAMP_US)]
Duration = Annotated[int, Field(strict=True, gt=0, le=MAX_TIMESTAMP_US)]
PositiveInt = Annotated[int, Field(strict=True, gt=0, le=2**31 - 1)]
Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
Filename = Annotated[str, StringConstraints(min_length=1, max_length=255)]
MediaKind = Literal["video", "audio", "image"]


class SchemaV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1] = 1

    @field_validator("schema_version", mode="before")
    @classmethod
    def version_is_integer(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("schema_version must be an integer")
        return value


class Resolution(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    width: PositiveInt
    height: PositiveInt


class FrameRate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    numerator: PositiveInt
    denominator: PositiveInt


class ProjectSettings(SchemaV1):
    resolution: Resolution = Field(
        default_factory=lambda: Resolution(width=1920, height=1080)
    )
    frame_rate: FrameRate = Field(
        default_factory=lambda: FrameRate(numerator=30, denominator=1)
    )


class MediaAsset(SchemaV1):
    id: UUID = Field(default_factory=uuid4)
    filename: Filename
    kind: MediaKind
    duration_us: Duration | None = None
    resolution: Resolution | None = None
    frame_rate: FrameRate | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    has_audio: bool = False

    @model_validator(mode="after")
    def validate_metadata(self) -> "MediaAsset":
        if self.kind == "image" and (
            self.duration_us is not None or self.frame_rate is not None
        ):
            raise ValueError("still images have no duration or frame rate")
        if self.kind == "audio" and (
            self.resolution or self.frame_rate or self.video_codec
        ):
            raise ValueError("audio assets have no visual metadata")
        if self.kind == "audio" and not self.has_audio:
            raise ValueError("audio assets must have an audio stream")
        if self.audio_codec and not self.has_audio:
            raise ValueError("an audio codec requires an audio stream")
        if self.kind == "image" and self.has_audio:
            raise ValueError("still images have no audio stream")
        return self


class Clip(SchemaV1):
    id: UUID = Field(default_factory=uuid4)
    asset_id: UUID
    source_start_us: Timestamp
    source_end_us: Duration
    timeline_start_us: Timestamp

    @model_validator(mode="after")
    def validate_time_range(self) -> "Clip":
        if self.source_end_us <= self.source_start_us:
            raise ValueError("source_end_us must be greater than source_start_us")
        if (
            self.timeline_start_us + self.source_end_us - self.source_start_us
            > MAX_TIMESTAMP_US
        ):
            raise ValueError("clip timeline end exceeds the supported timestamp range")
        return self


class Track(SchemaV1):
    id: UUID = Field(default_factory=uuid4)
    name: Name
    clips: tuple[Clip, ...] = ()


class Timeline(SchemaV1):
    tracks: tuple[Track, ...] = ()

    @model_validator(mode="after")
    def validate_ids(self) -> "Timeline":
        track_ids = {track.id for track in self.tracks}
        if len(track_ids) != len(self.tracks):
            raise ValueError("track IDs must be unique")
        clips = [clip for track in self.tracks for clip in track.clips]
        if len({clip.id for clip in clips}) != len(clips):
            raise ValueError("clip IDs must be unique across the timeline")
        return self


class ProjectSummary(SchemaV1):
    id: UUID = Field(default_factory=uuid4)
    name: Name
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @model_validator(mode="after")
    def validate_dates(self) -> "ProjectSummary":
        if self.updated_at < self.created_at:
            raise ValueError("updated_at cannot precede created_at")
        return self


class Project(ProjectSummary):
    settings: ProjectSettings = Field(default_factory=ProjectSettings)
    assets: tuple[MediaAsset, ...] = ()
    timeline: Timeline = Field(default_factory=Timeline)

    @model_validator(mode="after")
    def validate_asset_references(self) -> "Project":
        assets = {asset.id: asset for asset in self.assets}
        if len(assets) != len(self.assets):
            raise ValueError("asset IDs must be unique")
        for track in self.timeline.tracks:
            for clip in track.clips:
                asset = assets.get(clip.asset_id)
                if asset is None:
                    raise ValueError(
                        f"clip references an unknown asset: {clip.asset_id}"
                    )
                if (
                    asset.duration_us is not None
                    and clip.source_end_us > asset.duration_us
                ):
                    raise ValueError("clip source range exceeds the asset duration")
                if asset.kind == "image" and clip.source_start_us != 0:
                    raise ValueError("still image clips must start at source time zero")
        return self

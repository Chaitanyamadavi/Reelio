from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, StringConstraints, model_validator

from .schema import MAX_TIMESTAMP_US, Duration, SchemaV1, Timestamp

AudioRole = Literal["dialogue", "music", "voiceover", "effects"]
Sound = Literal[
    "whoosh", "impact", "pop", "click", "rise", "transition", "notification"
]
Gain = Annotated[float, Field(ge=-60, le=18, allow_inf_nan=False)]
AudioName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
]
Level = Annotated[float, Field(ge=-60, le=-6, allow_inf_nan=False)]


class Enhancement(SchemaV1):
    normalize: bool = False
    compress: bool = False
    denoise: bool = False
    speech_focus: bool = Field(default=False, exclude_if=lambda value: not value)


class GainPoint(SchemaV1):
    offset_us: Timestamp
    gain_db: Gain


class AudioClip(SchemaV1):
    id: UUID = Field(default_factory=uuid4)
    asset_id: UUID | None = None
    sound: Sound | None = None
    timeline_start_us: Timestamp = 0
    source_start_us: Timestamp = 0
    source_end_us: Duration
    duration_us: Duration | None = None
    loop_offset_us: Timestamp = 0
    gain_db: Gain = 0
    mute: bool = False
    fade_in_us: Timestamp = 0
    fade_out_us: Timestamp = 0
    keyframes: Annotated[tuple[GainPoint, ...], Field(max_length=24)] = ()
    enhancement: Enhancement = Field(default_factory=Enhancement)

    @property
    def length(self) -> int:
        return self.duration_us or self.source_end_us - self.source_start_us

    @property
    def end(self) -> int:
        return self.timeline_start_us + self.length

    @model_validator(mode="after")
    def validate_range(self) -> "AudioClip":
        if (self.asset_id is None) == (self.sound is None):
            raise ValueError("Choose one imported audio source or one built-in sound.")
        source_length = self.source_end_us - self.source_start_us
        if source_length <= 0 or self.end > MAX_TIMESTAMP_US:
            raise ValueError("Invalid audio source or timeline range.")
        if (
            self.duration_us is not None
            and not 0 <= self.loop_offset_us < source_length
        ):
            raise ValueError("Loop phase must be within the source range.")
        if self.duration_us is None and self.loop_offset_us:
            raise ValueError("Loop phase requires a loop duration.")
        if self.duration_us is not None and source_length < 50_000:
            raise ValueError("Loops require at least 50 ms of source audio.")
        if self.fade_in_us + self.fade_out_us > self.length:
            raise ValueError("Audio fades must fit within the clip.")
        offsets = [point.offset_us for point in self.keyframes]
        if offsets != sorted(set(offsets)) or any(
            point > self.length for point in offsets
        ):
            raise ValueError(
                "Gain keyframes must have unique, ordered offsets inside the clip."
            )
        return self


class AudioTrack(SchemaV1):
    id: UUID = Field(default_factory=uuid4)
    name: AudioName
    role: AudioRole
    clips: Annotated[tuple[AudioClip, ...], Field(max_length=100)] = ()
    gain_db: Gain = 0
    mute: bool = False
    solo: bool = False

    @model_validator(mode="after")
    def validate_clips(self) -> "AudioTrack":
        ordered = sorted(self.clips, key=lambda clip: clip.timeline_start_us)
        if any(
            left.end > right.timeline_start_us
            for left, right in zip(ordered, ordered[1:])
        ):
            raise ValueError("Audio clips on one track cannot overlap.")
        return self


class Ducking(SchemaV1):
    music_track_id: UUID
    dialogue_track_id: UUID | None = None
    threshold_db: Level = -28
    intensity: Annotated[float, Field(ge=1, le=20, allow_inf_nan=False)] = 6
    attack_ms: Annotated[int, Field(strict=True, ge=1, le=2000)] = 20
    release_ms: Annotated[int, Field(strict=True, ge=1, le=9000)] = 250


class AudioMix(SchemaV1):
    tracks: Annotated[tuple[AudioTrack, ...], Field(max_length=12)] = ()
    source_gain_db: Gain = 0
    source_mute: bool = False
    source_solo: bool = False
    source_enhancement: Enhancement = Field(default_factory=Enhancement)
    source_cut_fade_us: Annotated[int, Field(strict=True, ge=0, le=50_000)] = 0
    detached: Annotated[tuple[UUID, ...], Field(max_length=200)] = ()
    ducking: Ducking | None = None

    @model_validator(mode="after")
    def validate_ids(self) -> "AudioMix":
        tracks = {track.id: track for track in self.tracks}
        clips = [clip.id for track in self.tracks for clip in track.clips]
        if len(tracks) != len(self.tracks) or len(set(clips)) != len(clips):
            raise ValueError("Audio track and clip IDs must be unique.")
        if len(clips) > 250 or len(set(self.detached)) != len(self.detached):
            raise ValueError(
                "An audio mix supports up to 250 clips and unique source mutes."
            )
        if self.ducking:
            music = tracks.get(self.ducking.music_track_id)
            dialogue = tracks.get(self.ducking.dialogue_track_id)
            if not music or music.role != "music":
                raise ValueError("Choose a music track for ducking.")
            if self.ducking.dialogue_track_id and (
                not dialogue or dialogue.role not in ("dialogue", "voiceover")
            ):
                raise ValueError(
                    "Choose a dialogue or voiceover track as the ducking key."
                )
        return self


SOUND_LENGTHS: dict[Sound, int] = {
    "whoosh": 350_000,
    "impact": 300_000,
    "pop": 120_000,
    "click": 65_000,
    "rise": 600_000,
    "transition": 400_000,
    "notification": 300_000,
}

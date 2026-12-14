from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .audio_models import (
    SOUND_LENGTHS,
    AudioClip,
    AudioMix,
    AudioName,
    AudioRole,
    AudioTrack,
    Ducking,
    Enhancement,
    Gain,
    GainPoint,
    Sound,
)
from .errors import InvalidEdit
from .models import Project, Timeline
from .schema import Duration, Timestamp


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateTrack(Command):
    operation: Literal["create_track"]
    name: AudioName
    role: AudioRole


class TrackSettings(Command):
    operation: Literal["track_settings"]
    track_id: UUID
    gain_db: Gain
    mute: bool | None = None
    solo: bool | None = None


class AddAudio(Command):
    operation: Literal["add_clip"]
    track_id: UUID | None = None
    role: AudioRole = "music"
    asset_id: UUID | None = None
    sound: Sound | None = None
    start_us: Timestamp = 0
    source_start_us: Timestamp = 0
    source_end_us: Duration | None = None
    loop_duration_us: Duration | None = None
    gain_db: Gain = 0


class EditAudio(Command):
    operation: Literal["edit_clip"]
    clip_id: UUID
    start_us: Timestamp | None = None
    source_start_us: Timestamp | None = None
    source_end_us: Duration | None = None
    loop_duration_us: Duration | None = None
    gain_db: Gain | None = None
    mute: bool | None = None
    fade_in_us: Timestamp | None = None
    fade_out_us: Timestamp | None = None
    keyframes: tuple[GainPoint, ...] | None = None
    enhancement: Enhancement | None = None


class DeleteAudio(Command):
    operation: Literal["delete_clip"]
    clip_id: UUID


class SplitAudio(Command):
    operation: Literal["split_clip"]
    clip_id: UUID
    at_us: Timestamp


class ExtractAudio(Command):
    operation: Literal["extract"]
    video_clip_id: UUID


class RestoreSource(Command):
    operation: Literal["restore_source"]
    video_clip_id: UUID


class SourceSettings(Command):
    operation: Literal["source_settings"]
    gain_db: Gain = 0
    mute: bool = False
    solo: bool = False
    enhancement: Enhancement = Field(default_factory=Enhancement)


class SetDucking(Command):
    operation: Literal["ducking"]
    configuration: Ducking | None = None


class SoundDesign(Command):
    operation: Literal["sound_design"]
    minimum_spacing_us: Annotated[int, Field(strict=True, ge=50_000, le=3_000_000)] = (
        450_000
    )
    max_effects: Annotated[int, Field(strict=True, ge=1, le=40)] = 16
    gain_db: Gain = -13
    include_scenes: bool = False


AudioOperation = Annotated[
    CreateTrack
    | TrackSettings
    | AddAudio
    | EditAudio
    | DeleteAudio
    | SplitAudio
    | ExtractAudio
    | RestoreSource
    | SourceSettings
    | SetDucking
    | SoundDesign,
    Field(discriminator="operation"),
]


def replace_track(mix: AudioMix, track: AudioTrack) -> AudioMix:
    tracks = tuple(item for item in mix.tracks if item.id != track.id)
    if len(tracks) == len(mix.tracks):
        tracks = (*tracks, track)
    else:
        tracks = tuple(track if item.id == track.id else item for item in mix.tracks)
    return AudioMix.model_validate({**dict(mix), "tracks": tracks})


def audio_track(mix: AudioMix, track_id: UUID) -> AudioTrack:
    for track in mix.tracks:
        if track.id == track_id:
            return track
    raise InvalidEdit("Audio track not found.")


def find_audio(mix: AudioMix, clip_id: UUID) -> tuple[AudioTrack, AudioClip]:
    for track in mix.tracks:
        for clip in track.clips:
            if clip.id == clip_id:
                return track, clip
    raise InvalidEdit("Audio clip not found.")


def track_clips(
    mix: AudioMix, track: AudioTrack, clips: tuple[AudioClip, ...]
) -> AudioMix:
    return replace_track(
        mix, AudioTrack.model_validate({**dict(track), "clips": clips})
    )


def source_length(project: Project, asset_id: UUID | None) -> int:
    for asset in project.assets:
        if asset.id == asset_id and asset.has_audio and asset.duration_us:
            return asset.duration_us
    raise InvalidEdit("Choose imported media with audio and a known duration.")


def picture_span(timeline: Timeline) -> int:
    return max(
        (
            clip.timeline_start_us + clip.source_end_us - clip.source_start_us
            for track in timeline.tracks[:1]
            for clip in track.clips
        ),
        default=0,
    )


def extract(project: Project, mix: AudioMix, video_id: UUID) -> AudioMix:
    if video_id in mix.detached:
        raise InvalidEdit("Audio is already detached from this picture clip.")
    for track in project.timeline.tracks:
        for clip in track.clips:
            if clip.id == video_id:
                source_length(project, clip.asset_id)
                extracted = AudioClip(
                    asset_id=clip.asset_id,
                    timeline_start_us=clip.timeline_start_us,
                    source_start_us=clip.source_start_us,
                    source_end_us=clip.source_end_us,
                )
                added = replace_track(
                    mix,
                    AudioTrack(
                        name="Detached dialogue", role="dialogue", clips=(extracted,)
                    ),
                )
                return AudioMix.model_validate(
                    {**dict(added), "detached": (*mix.detached, video_id)}
                )
    raise InvalidEdit("Picture clip not found.")


def add_effects(timeline: Timeline, mix: AudioMix, options: SoundDesign) -> AudioMix:
    span = picture_span(timeline)
    if options.include_scenes:
        span = max(span, max((scene.end_us for scene in timeline.scenes), default=0))
    if not span:
        raise InvalidEdit("Add a picture clip or scene before placing sound effects.")
    events: dict[int, Sound] = {
        item.start_us: "pop"
        if item.kind in ("callout", "image_overlay", "counter")
        else "whoosh"
        for item in timeline.motion
    }
    for _start, cut, _end in timeline.transition_windows().values():
        events[cut] = "transition"
    if options.include_scenes:
        for scene in timeline.scenes:
            if scene.start_us and any(
                layer.kind in {"text", "motion"} for layer in scene.layers
            ):
                events.setdefault(scene.start_us, "rise")
    occupied = [
        clip
        for track in mix.tracks
        for clip in track.clips
        if track.role == "effects" or clip.sound
    ]
    new = []
    for start, sound in sorted(events.items()):
        duration = min(span - start, SOUND_LENGTHS[sound])
        if duration < 25_000 or any(
            start < existing.end
            and start + duration > existing.timeline_start_us
            or abs(start - existing.timeline_start_us) < options.minimum_spacing_us
            for existing in (*occupied, *new)
        ):
            continue
        new.append(
            AudioClip(
                sound=sound,
                timeline_start_us=start,
                source_end_us=duration,
                gain_db=options.gain_db,
            )
        )
        if len(new) >= options.max_effects:
            break
    if not new:
        return mix
    track = next(
        (
            track
            for track in mix.tracks
            if track.role == "effects" and track.name == "Sound design"
        ),
        None,
    )
    return (
        track_clips(mix, track, (*track.clips, *new))
        if track
        else replace_track(
            mix,
            AudioTrack(name="Sound design", role="effects", clips=tuple(new)),
        )
    )


def gain_at(clip: AudioClip, offset_us: int) -> float:
    previous_time, previous_gain = 0, clip.gain_db
    for point in clip.keyframes:
        if point.offset_us > offset_us:
            ratio = (offset_us - previous_time) / (point.offset_us - previous_time)
            return previous_gain + ratio * (point.gain_db - previous_gain)
        previous_time, previous_gain = point.offset_us, point.gain_db
    return previous_gain


def split_audio(clip: AudioClip, at: int) -> tuple[AudioClip, AudioClip]:
    offset = at - clip.timeline_start_us
    if not 0 < offset < clip.length:
        raise InvalidEdit("Split time must be inside the audio clip.")
    if offset < clip.fade_in_us or clip.length - offset < clip.fade_out_us:
        raise InvalidEdit("Split outside the fades or shorten them first.")
    values = dict(clip)
    values.pop("id")
    left = dict(values)
    right = dict(values)
    if clip.duration_us is None:
        left["source_end_us"] = clip.source_start_us + offset
        right["source_start_us"] = clip.source_start_us + offset
    else:
        left["duration_us"] = offset
        right["duration_us"] = clip.length - offset
        right["loop_offset_us"] = (clip.loop_offset_us + offset) % (
            clip.source_end_us - clip.source_start_us
        )
    level = gain_at(clip, offset)
    left_points = tuple(point for point in clip.keyframes if point.offset_us < offset)
    if clip.keyframes:
        left_points = (*left_points, GainPoint(offset_us=offset, gain_db=level))
    right_points = tuple(
        GainPoint(offset_us=point.offset_us - offset, gain_db=point.gain_db)
        for point in clip.keyframes
        if point.offset_us > offset
    )
    return (
        AudioClip(
            **(left | {"id": clip.id, "fade_out_us": 0, "keyframes": left_points})
        ),
        AudioClip(
            **(
                right
                | {
                    "timeline_start_us": at,
                    "fade_in_us": 0,
                    "gain_db": level,
                    "keyframes": right_points,
                }
            )
        ),
    )


def _edit(profile: AudioMix, project: Project, operation: AudioOperation) -> AudioMix:
    match operation:
        case CreateTrack():
            return replace_track(
                profile, AudioTrack(name=operation.name, role=operation.role)
            )
        case TrackSettings():
            track = audio_track(profile, operation.track_id)
            return replace_track(
                profile,
                track.model_copy(
                    update=operation.model_dump(
                        include={"gain_db", "mute", "solo"}, exclude_none=True
                    )
                ),
            )
        case AddAudio():
            track = (
                audio_track(profile, operation.track_id)
                if operation.track_id
                else AudioTrack(
                    name={
                        "dialogue": "Dialogue",
                        "music": "Music",
                        "voiceover": "Voiceover",
                        "effects": "Sound effects",
                    }[operation.role],
                    role=operation.role,
                )
            )
            maximum = (
                SOUND_LENGTHS[operation.sound]
                if operation.sound
                else source_length(project, operation.asset_id)
            )
            clip = AudioClip(
                asset_id=operation.asset_id,
                sound=operation.sound,
                timeline_start_us=operation.start_us,
                source_start_us=operation.source_start_us,
                source_end_us=operation.source_end_us or maximum,
                duration_us=operation.loop_duration_us,
                gain_db=operation.gain_db,
            )
            return track_clips(profile, track, (*track.clips, clip))
        case ExtractAudio():
            return extract(project, profile, operation.video_clip_id)
        case RestoreSource():
            return profile.model_copy(
                update={
                    "detached": tuple(
                        identifier
                        for identifier in profile.detached
                        if identifier != operation.video_clip_id
                    )
                }
            )
        case SourceSettings():
            return profile.model_copy(
                update={
                    "source_gain_db": operation.gain_db,
                    "source_mute": operation.mute,
                    "source_solo": operation.solo,
                    "source_enhancement": operation.enhancement,
                }
            )
        case SetDucking():
            return AudioMix.model_validate(
                {**dict(profile), "ducking": operation.configuration}
            )
        case SoundDesign():
            return add_effects(project.timeline, profile, operation)
        case EditAudio() | DeleteAudio() | SplitAudio():
            track, clip = find_audio(profile, operation.clip_id)
            remaining = tuple(item for item in track.clips if item.id != clip.id)
            if isinstance(operation, SplitAudio):
                return track_clips(
                    profile, track, (*remaining, *split_audio(clip, operation.at_us))
                )
            if isinstance(operation, DeleteAudio):
                return track_clips(profile, track, remaining)
            changes = operation.model_dump(
                exclude={"operation", "clip_id"}, exclude_unset=True
            )
            if "start_us" in changes:
                changes["timeline_start_us"] = changes.pop("start_us")
            if "loop_duration_us" in changes:
                changes["duration_us"] = changes.pop("loop_duration_us")
                changes["loop_offset_us"] = 0
            changed = AudioClip.model_validate({**dict(clip), **changes})
            return track_clips(profile, track, (*remaining, changed))


def apply_audio(project: Project, command: AudioOperation) -> Timeline:
    try:
        current = project.timeline.audio or AudioMix()
        mix = _edit(current, project, command)
        if mix == current:
            return project.timeline
        timeline = project.timeline.model_copy(update={"audio": mix})
        return Project.model_validate({**dict(project), "timeline": timeline}).timeline
    except ValidationError as error:
        raise InvalidEdit(
            error.errors()[0]["msg"].removeprefix("Value error, ")
        ) from error

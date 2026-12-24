from collections.abc import Callable
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .audio_models import AudioMix
from .errors import EditConflict, InvalidEdit
from .models import (
    Clip,
    Duration,
    MediaAsset,
    Name,
    Project,
    SchemaV1,
    Timeline,
    Timestamp,
    Track,
)
from .visual import copy_clip_visual, retain_visual

HISTORY_LIMIT = 50
MAX_BATCH_EDITS = 50


class CutCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AddClip(CutCommand):
    operation: Literal["add"] = "add"
    asset_id: UUID
    clip_id: UUID | None = None
    track_id: UUID | None = None
    new_track_name: Name | None = None
    timeline_start_us: Timestamp | None = None
    source_start_us: Timestamp = 0
    source_end_us: Duration | None = None


class TrimClip(CutCommand):
    operation: Literal["trim"] = "trim"
    clip_id: UUID
    source_start_us: Timestamp
    source_end_us: Duration


class SplitClip(CutCommand):
    operation: Literal["split"] = "split"
    clip_id: UUID
    timeline_time_us: Timestamp
    right_clip_id: UUID | None = None


class MoveClip(CutCommand):
    operation: Literal["move"] = "move"
    clip_id: UUID
    timeline_start_us: Timestamp
    track_id: UUID | None = None


class DeleteClip(CutCommand):
    operation: Literal["delete", "ripple_delete"] = "delete"
    clip_id: UUID


CutOperation = Annotated[
    AddClip | TrimClip | SplitClip | MoveClip | DeleteClip,
    Field(discriminator="operation"),
]
CutBatch = Annotated[
    tuple[CutOperation, ...], Field(min_length=1, max_length=MAX_BATCH_EDITS)
]
HistoryAction = Literal["undo", "redo"]
TimelineEdit = CutOperation | CutBatch | HistoryAction | Callable[[Project], Timeline]
HistoryStack = Annotated[tuple[Timeline, ...], Field(max_length=HISTORY_LIMIT)]


class TimelineHistory(SchemaV1):
    revision: Timestamp = 0
    undo: HistoryStack = ()
    redo: HistoryStack = ()


class TimelineState(BaseModel):
    revision: Timestamp
    timeline: Timeline
    can_undo: bool
    can_redo: bool


def clip_duration(clip: Clip) -> int:
    return clip.source_end_us - clip.source_start_us


def clip_end(clip: Clip) -> int:
    return clip.timeline_start_us + clip_duration(clip)


def ordered_clips(track: Track) -> tuple[Clip, ...]:
    return tuple(
        sorted(track.clips, key=lambda clip: (clip.timeline_start_us, clip.id))
    )


def validate_no_overlaps(timeline: Timeline) -> None:
    for track in timeline.tracks:
        clips = ordered_clips(track)
        if any(
            clip_end(left) > right.timeline_start_us
            for left, right in zip(clips, clips[1:])
        ):
            raise InvalidEdit(f"Clips overlap on track “{track.name}”.")


def _asset(project: Project, asset_id: UUID) -> MediaAsset:
    for asset in project.assets:
        if asset.id == asset_id:
            return asset
    raise InvalidEdit("The media asset is not imported into this project.")


def _track(timeline: Timeline, track_id: UUID) -> Track:
    for track in timeline.tracks:
        if track.id == track_id:
            return track
    raise InvalidEdit("The destination track does not exist.")


def _find_clip(timeline: Timeline, clip_id: UUID) -> tuple[Track, Clip]:
    for track in timeline.tracks:
        for clip in track.clips:
            if clip.id == clip_id:
                return track, clip
    raise InvalidEdit("The clip does not exist on this timeline.")


def _update_clip(clip: Clip, **changes: object) -> Clip:
    return Clip.model_validate({**dict(clip), **changes})


def _replace_tracks(timeline: Timeline, *changed: Track) -> Timeline:
    replacements = {track.id: track for track in changed}
    tracks = tuple(replacements.pop(track.id, track) for track in timeline.tracks)
    tracks += tuple(replacements.values())
    mix = timeline.audio
    ids = {clip.id for track in tracks for clip in track.clips}
    if mix and mix.detached:
        mix = mix.model_copy(
            update={"detached": tuple(item for item in mix.detached if item in ids)}
        )
    camera = tuple(item for item in timeline.camera if item.clip_id in ids)
    return Timeline.model_validate(
        {
            **dict(timeline),
            "tracks": tracks,
            "audio": mix,
            "camera": camera,
            "visual": retain_visual(
                timeline, (clip for track in tracks for clip in track.clips)
            ),
        }
    )


def _with_clips(track: Track, clips: tuple[Clip, ...]) -> Track:
    return Track(
        id=track.id,
        name=track.name,
        clips=tuple(sorted(clips, key=lambda c: c.timeline_start_us)),
    )


def _require_source_duration(asset: MediaAsset) -> None:
    if asset.kind != "image" and asset.duration_us is None:
        raise InvalidEdit("This media has no known source duration.")


def _add_clip(project: Project, operation: AddClip) -> Timeline:
    timeline = project.timeline
    asset = _asset(project, operation.asset_id)
    _require_source_duration(asset)
    if operation.track_id is not None and operation.new_track_name is not None:
        raise InvalidEdit("Choose an existing track or a name for a new track.")
    if operation.track_id is not None:
        track = _track(timeline, operation.track_id)
    elif operation.new_track_name is not None or not timeline.tracks:
        track = Track(name=operation.new_track_name or "Primary")
    else:
        track = timeline.tracks[0]
    end = (
        operation.source_end_us
        if operation.source_end_us is not None
        else asset.duration_us
    )
    if end is None:
        raise InvalidEdit(
            "Set a source end to specify the still image’s hold duration."
        )
    start = operation.timeline_start_us
    if start is None:
        start = max((clip_end(clip) for clip in track.clips), default=0)
    clip = Clip(
        id=operation.clip_id or uuid4(),
        asset_id=asset.id,
        source_start_us=operation.source_start_us,
        source_end_us=end,
        timeline_start_us=start,
    )
    return _replace_tracks(timeline, _with_clips(track, (*track.clips, clip)))


def _trim_clip(project: Project, operation: TrimClip) -> Timeline:
    track, clip = _find_clip(project.timeline, operation.clip_id)
    _require_source_duration(_asset(project, clip.asset_id))
    trimmed = _update_clip(
        clip,
        source_start_us=operation.source_start_us,
        source_end_us=operation.source_end_us,
    )
    return _replace_tracks(
        project.timeline,
        _with_clips(
            track,
            tuple(trimmed if item.id == clip.id else item for item in track.clips),
        ),
    )


def _split_clip(project: Project, operation: SplitClip) -> Timeline:
    track, clip = _find_clip(project.timeline, operation.clip_id)
    position = operation.timeline_time_us
    if not clip.timeline_start_us < position < clip_end(clip):
        raise InvalidEdit("Split time must be strictly inside the clip.")
    cut = clip.source_start_us + position - clip.timeline_start_us
    left = _update_clip(clip, source_end_us=cut)
    right = _update_clip(
        clip,
        id=operation.right_clip_id or uuid4(),
        timeline_start_us=position,
        source_start_us=cut,
    )
    if clip.subject_path:
        right = _update_clip(
            right,
            subject_path=clip.subject_path.model_copy(
                update={"id": uuid4(), "clip_id": right.id}
            ),
        )
    if _asset(project, clip.asset_id).kind == "image":
        right = _update_clip(
            right, source_start_us=0, source_end_us=clip.source_end_us - cut
        )
    others = tuple(item for item in track.clips if item.id != clip.id)
    timeline = project.timeline
    updated = _replace_tracks(timeline, _with_clips(track, (*others, left, right)))
    if timeline.audio and clip.id in timeline.audio.detached:
        mix = AudioMix.model_validate(
            {**dict(timeline.audio), "detached": (*timeline.audio.detached, right.id)}
        )
        updated = Timeline.model_validate({**dict(updated), "audio": mix})
    if effect := next(
        (item for item in timeline.camera if item.clip_id == clip.id), None
    ):
        inherited = effect.model_copy(update={"id": uuid4(), "clip_id": right.id})
        updated = Timeline.model_validate(
            {**dict(updated), "camera": (*updated.camera, inherited)}
        )
    if updated.visual:
        updated = Timeline.model_validate(
            {
                **dict(updated),
                "visual": copy_clip_visual(updated.visual, clip.id, (right.id,)),
            }
        )
    return updated


def _move_clip(project: Project, operation: MoveClip) -> Timeline:
    track, clip = _find_clip(project.timeline, operation.clip_id)
    destination = (
        _track(project.timeline, operation.track_id) if operation.track_id else track
    )
    moved = _update_clip(clip, timeline_start_us=operation.timeline_start_us)
    remaining = tuple(item for item in track.clips if item.id != clip.id)
    if destination.id == track.id:
        return _replace_tracks(
            project.timeline, _with_clips(track, (*remaining, moved))
        )
    return _replace_tracks(
        project.timeline,
        _with_clips(track, remaining),
        _with_clips(destination, (*destination.clips, moved)),
    )


def _delete_clip(project: Project, operation: DeleteClip) -> Timeline:
    track, clip = _find_clip(project.timeline, operation.clip_id)
    remaining = tuple(item for item in track.clips if item.id != clip.id)
    if operation.operation == "ripple_delete":
        remaining = tuple(
            _update_clip(
                item, timeline_start_us=item.timeline_start_us - clip_duration(clip)
            )
            if item.timeline_start_us >= clip_end(clip)
            else item
            for item in remaining
        )
    return _replace_tracks(project.timeline, _with_clips(track, remaining))


def apply_cut(project: Project, operation: CutOperation) -> Timeline:
    validate_no_overlaps(project.timeline)
    try:
        match operation:
            case AddClip():
                timeline = _add_clip(project, operation)
            case TrimClip():
                timeline = _trim_clip(project, operation)
            case SplitClip():
                timeline = _split_clip(project, operation)
            case MoveClip():
                timeline = _move_clip(project, operation)
            case DeleteClip():
                timeline = _delete_clip(project, operation)
            case _:
                raise InvalidEdit("Unknown cut operation.")
        validate_no_overlaps(timeline)
        Project.model_validate({**dict(project), "timeline": timeline})
    except ValidationError as error:
        raise InvalidEdit(
            error.errors()[0]["msg"].removeprefix("Value error, ")
        ) from error
    return timeline


def apply_cut_batch(project: Project, edits: CutBatch) -> Timeline:
    if not 1 <= len(edits) <= MAX_BATCH_EDITS:
        raise InvalidEdit(f"A batch requires 1 to {MAX_BATCH_EDITS} edits.")
    for index, edit in enumerate(edits, start=1):
        try:
            timeline = apply_cut(project, edit)
        except InvalidEdit as error:
            raise InvalidEdit(f"Edit {index}: {error}") from error
        project = project.model_copy(update={"timeline": timeline})
    return project.timeline


def change_timeline(
    project: Project,
    history: TimelineHistory,
    action: TimelineEdit,
) -> tuple[Timeline, TimelineHistory]:
    undo, redo = history.undo, history.redo
    if action == "undo":
        if not undo:
            raise EditConflict("There is no timeline edit to undo.")
        timeline, undo, redo = undo[-1], undo[:-1], (*redo, project.timeline)
    elif action == "redo":
        if not redo:
            raise EditConflict("There is no timeline edit to redo.")
        timeline, undo, redo = redo[-1], (*undo, project.timeline), redo[:-1]
    else:
        if callable(action):
            timeline = action(project)
        elif isinstance(action, tuple):
            timeline = apply_cut_batch(project, action)
        else:
            timeline = apply_cut(project, action)
        if timeline == project.timeline:
            return timeline, history
        undo, redo = (*undo, project.timeline), ()
    return timeline, TimelineHistory(
        revision=history.revision + 1,
        undo=undo[-HISTORY_LIMIT:],
        redo=redo[-HISTORY_LIMIT:],
    )

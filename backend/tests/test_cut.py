from datetime import UTC, datetime
from uuid import uuid4

import pytest

from reelio_core.cut import (
    HISTORY_LIMIT,
    AddClip,
    DeleteClip,
    MoveClip,
    SplitClip,
    TimelineHistory,
    TrimClip,
    apply_cut,
    change_timeline,
)
from reelio_core.errors import EditConflict, InvalidEdit
from reelio_core.models import MediaAsset, Project


@pytest.fixture
def project():
    now = datetime.now(UTC)
    return Project(
        name="Cut project",
        created_at=now,
        updated_at=now,
        assets=(MediaAsset(filename="video.mp4", kind="video", duration_us=1_000_000),),
    )


def edit(project, operation):
    return project.model_copy(update={"timeline": apply_cut(project, operation)})


def add(project, start=None, end=100, **options):
    return edit(
        project,
        AddClip(
            asset_id=project.assets[0].id,
            timeline_start_us=start,
            source_end_us=end,
            **options,
        ),
    )


def test_trim_and_split_preserve_asset_and_timeline_positions(project):
    original = add(project, start=1000, end=600)
    clip = original.timeline.tracks[0].clips[0]
    trimmed = edit(
        original, TrimClip(clip_id=clip.id, source_start_us=100, source_end_us=500)
    )
    result = edit(trimmed, SplitClip(clip_id=clip.id, timeline_time_us=1200))
    left, right = result.timeline.tracks[0].clips
    assert (
        left.id,
        left.source_start_us,
        left.source_end_us,
        left.timeline_start_us,
    ) == (
        clip.id,
        100,
        300,
        1000,
    )
    assert right.id != left.id
    assert (right.source_start_us, right.source_end_us, right.timeline_start_us) == (
        300,
        500,
        1200,
    )
    assert left.asset_id == right.asset_id == project.assets[0].id
    assert result.assets == original.assets
    assert original.timeline.tracks[0].clips == (clip,)


def test_rejects_overlap_unknown_assets_and_source_bounds(project):
    project = add(project, start=500, end=200)
    clip = project.timeline.tracks[0].clips[0]
    for operation in (
        AddClip(asset_id=uuid4(), source_end_us=10),
        AddClip(asset_id=clip.asset_id, track_id=uuid4(), source_end_us=10),
        AddClip(asset_id=clip.asset_id, source_end_us=1_000_001),
        AddClip(asset_id=clip.asset_id, timeline_start_us=699, source_end_us=10),
        TrimClip(clip_id=clip.id, source_end_us=100, source_start_us=100),
        TrimClip(clip_id=clip.id, source_end_us=1_000_001, source_start_us=0),
        SplitClip(clip_id=clip.id, timeline_time_us=500),
        SplitClip(clip_id=clip.id, timeline_time_us=700),
        DeleteClip(clip_id=uuid4()),
    ):
        with pytest.raises(InvalidEdit):
            apply_cut(project, operation)
    assert add(project, start=700).timeline.tracks[0].clips[1].timeline_start_us == 700


def test_move_delete_and_ripple_only_affect_the_selected_track(project):
    project = add(add(add(project, 20), 150), 300)
    project = add(project, 25, new_track_name="Second")
    main, other = project.timeline.tracks
    first, middle, last = main.clips
    with pytest.raises(InvalidEdit, match="overlap"):
        apply_cut(project, MoveClip(clip_id=last.id, timeline_start_us=100))
    moved = edit(
        project, MoveClip(clip_id=last.id, timeline_start_us=125, track_id=other.id)
    )
    assert moved.timeline.tracks[1].clips[1].id == last.id
    assert moved.timeline.tracks[1].clips[1].timeline_start_us == 125
    deleted = edit(project, DeleteClip(clip_id=middle.id))
    assert deleted.timeline.tracks[0].clips == (first, last)
    ripple = edit(project, DeleteClip(clip_id=middle.id, operation="ripple_delete"))
    assert [clip.timeline_start_us for clip in ripple.timeline.tracks[0].clips] == [
        20,
        200,
    ]
    assert ripple.timeline.tracks[1] == other


def test_still_holds_split_without_advancing_source_time(project):
    still = MediaAsset(filename="still.png", kind="image")
    project = project.model_copy(update={"assets": (still,)})
    with pytest.raises(InvalidEdit, match="hold duration"):
        apply_cut(project, AddClip(asset_id=still.id))
    project = add(project, 20, 100)
    clip = project.timeline.tracks[0].clips[0]
    left, right = (
        apply_cut(project, SplitClip(clip_id=clip.id, timeline_time_us=50))
        .tracks[0]
        .clips
    )
    assert (left.source_start_us, left.source_end_us) == (0, 30)
    assert (right.source_start_us, right.source_end_us) == (0, 70)


def test_bounded_undo_redo_and_new_edit_invalidate_redo(project):
    history = TimelineHistory()
    with pytest.raises(EditConflict):
        change_timeline(project, history, "undo")
    for _ in range(HISTORY_LIMIT + 3):
        timeline, history = change_timeline(
            project,
            history,
            AddClip(
                asset_id=project.assets[0].id,
                source_end_us=1,
            ),
        )
        project = project.model_copy(update={"timeline": timeline})
    assert len(history.undo) == HISTORY_LIMIT
    prior, undone = change_timeline(project, history, "undo")
    undone_project = project.model_copy(update={"timeline": prior})
    assert len(prior.tracks[0].clips) == HISTORY_LIMIT + 2
    restored, redone = change_timeline(undone_project, undone, "redo")
    assert restored == project.timeline and redone.revision == HISTORY_LIMIT + 5
    clip = prior.tracks[0].clips[-1]
    same, same_history = change_timeline(
        undone_project,
        undone,
        MoveClip(
            clip_id=clip.id,
            timeline_start_us=clip.timeline_start_us,
        ),
    )
    assert same == prior and same_history == undone
    _, replaced = change_timeline(undone_project, undone, DeleteClip(clip_id=clip.id))
    assert not replaced.redo

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from reelio_core.models import (
    MAX_TIMESTAMP_US,
    Clip,
    FrameRate,
    MediaAsset,
    Project,
    ProjectSettings,
    Timeline,
    Track,
)


def make_project(**changes):
    now = datetime.now(UTC)
    return Project.model_validate(
        {"name": "Example", "created_at": now, "updated_at": now, **changes}
    )


def make_clip(asset_id=None, **changes):
    return Clip.model_validate(
        {
            "asset_id": asset_id or uuid4(),
            "source_start_us": 100,
            "source_end_us": 200,
            "timeline_start_us": 300,
            **changes,
        }
    )


def test_versioned_project_round_trips_multiple_tracks_and_assets():
    video = MediaAsset(filename="sample.mov", kind="video", duration_us=200)
    image = MediaAsset(filename="still.png", kind="image")
    timeline = Timeline(
        tracks=(
            Track(name="Main", clips=(make_clip(video.id),)),
            Track(name="Overlay", clips=(make_clip(image.id, source_start_us=0),)),
        )
    )
    settings = ProjectSettings(frame_rate=FrameRate(numerator=30000, denominator=1001))
    project = make_project(settings=settings, assets=(video, image), timeline=timeline)

    assert Project.model_validate_json(project.model_dump_json()) == project
    document = project.model_dump()
    for item in (
        document,
        document["settings"],
        document["assets"][0],
        document["timeline"],
        document["timeline"]["tracks"][0],
        document["timeline"]["tracks"][0]["clips"][0],
    ):
        assert item["schema_version"] == 1
    assert make_project().id != project.id
    assert video.id != image.id


@pytest.mark.parametrize("version", [2, 0, True, "1", 1.0])
def test_unsupported_schema_versions(version):
    with pytest.raises(ValidationError):
        make_project(schema_version=version)
    with pytest.raises(ValidationError):
        make_project(timeline={"schema_version": version})


@pytest.mark.parametrize(
    "changes",
    [
        {"source_start_us": -1},
        {"source_start_us": True},
        {"source_end_us": 200.1},
        {"source_end_us": 200.0},
        {"source_end_us": "200"},
        {"source_end_us": 100},
        {"source_end_us": 99},
        {"timeline_start_us": -1},
        {"timeline_start_us": MAX_TIMESTAMP_US},
    ],
)
def test_clip_rejects_invalid_timestamp_ranges(changes):
    with pytest.raises(ValidationError):
        make_clip(**changes)


def test_project_rejects_invalid_references_and_ids():
    video = MediaAsset(filename="sample.mp4", kind="video", duration_us=199)
    still = MediaAsset(filename="still.png", kind="image")
    for assets, clip in (
        ((), make_clip(video.id)),
        ((video,), make_clip(video.id)),
        ((still,), make_clip(still.id)),
        ((video, video), make_clip(video.id, source_end_us=199)),
    ):
        with pytest.raises(ValidationError):
            make_project(
                assets=assets,
                timeline=Timeline(tracks=(Track(name="A", clips=(clip,)),)),
            )

    clip = make_clip(video.id)
    track = Track(name="A", clips=(clip,))
    with pytest.raises(ValidationError, match="track IDs"):
        Timeline(tracks=(track, track))
    with pytest.raises(ValidationError, match="clip IDs"):
        Timeline(tracks=(track, Track(name="B", clips=(clip,))))


def test_metadata_and_project_settings_constraints():
    with pytest.raises(ValidationError):
        MediaAsset(filename="still.png", kind="image", duration_us=1)
    with pytest.raises(ValidationError):
        MediaAsset(filename="audio.wav", kind="audio")
    with pytest.raises(ValidationError):
        ProjectSettings.model_validate({"resolution": {"width": 0, "height": 1080}})
    with pytest.raises(ValidationError):
        FrameRate(numerator=30000, denominator=0)
    with pytest.raises(ValidationError):
        make_project(updated_at=datetime.now(UTC) - timedelta(days=1))
    with pytest.raises(ValidationError):
        make_project(updated_at=datetime.now())

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from reelio_api.main import app
from reelio_api.projects import get_project_store
from reelio_core.camera import apply_layout
from reelio_core.camera_models import CameraEffect, OutputLayout
from reelio_core.errors import InvalidEdit
from reelio_core.models import (
    Clip,
    ProjectSettings,
    Resolution,
    TextElement,
    TextStyle,
    Timeline,
    Track,
    WordAccent,
    WordTiming,
)
from reelio_core.scene import Assemble, edit_scenes
from reelio_core.scene_models import BoardScene, Storyboard, TemplateOptions
from reelio_core.store import ProjectStore
from reelio_core.typography import resolve_text
from reelio_director.draft import Punch, Treatment
from reelio_render.ffmpeg import build_plan
from reelio_render.jobs import proposal_key
from reelio_render.subtitles import build_ass


def test_proposal_is_scoped_and_preview_identity_changes():
    clip = Clip(
        asset_id=uuid4(),
        timeline_start_us=0,
        source_start_us=4000000,
        source_end_us=20000000,
    )
    cue = TextElement(
        text="Never surrender",
        asset_id=clip.asset_id,
        start_us=9500000,
        end_us=11000000,
        words=(
            WordTiming(text="Never", start_us=9500000, end_us=10400000),
            WordTiming(text="surrender", start_us=10500000, end_us=11000000),
        ),
    )
    timeline = Timeline(
        tracks=(Track(name="Video", clips=(clip,)),),
        text=(cue,),
        camera=(CameraEffect(clip_id=clip.id, start_us=4000000, end_us=20000000),),
    )
    project = SimpleNamespace(timeline=timeline)
    style = TextStyle(
        colour="#00FFFF",
        accents=(WordAccent(index=1, colour="#00FF00"),),
        animation="reveal",
    )
    proposal = Treatment(
        styles={cue.id: style}, punch=Punch(offset_us=6500000, zoom=1.32, attack_ms=100)
    )
    changed = proposal.apply(project)
    assert changed.tracks == timeline.tracks
    assert not timeline.camera[0].keyframes
    assert proposal_key(changed, None) != proposal_key(timeline, None)
    assert proposal_key(changed, None) != proposal_key(
        changed, ("9:16", OutputLayout(framing="fit"))
    )
    assert proposal_key(changed, None) == proposal_key(proposal.apply(project), None)
    for w, h in ((720, 1280), (1280, 720)):
        ass = build_ass(resolve_text(changed), Resolution(width=w, height=h))
        assert r"\t(999,1000,\1c&H00FF00&" in ass
        assert "0:00:05.50,0:00:07.00" in ass
    with pytest.raises(InvalidEdit):
        Treatment(styles={uuid4(): style}).apply(project)


def test_editor_consent_precedes_external_work(tmp_path, monkeypatch):
    monkeypatch.setitem(
        app.dependency_overrides, get_project_store, lambda: ProjectStore(tmp_path)
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        for headers in (
            {},
            {"X-Reelio-Director-Consent": "user-approved", "X-Reelio-Client": "mcp"},
        ):
            result = client.post(
                "/api/director/suggest",
                headers=headers,
                json={"provider": "codex", "context": "brief", "task": "storyboard"},
            )
            assert result.status_code == 422
            assert "approve" in result.text.lower()


@pytest.mark.parametrize(
    ("animation", "tag"),
    [
        ("none", r"\pos"),
        ("fade", r"\alpha"),
        ("pop", r"\fscx72"),
        ("slide", r"\move"),
        ("reveal", r"\alpha"),
    ],
)
def test_animation_without_word_times_uses_the_phrase_clock(animation, tag):
    element = TextElement(
        text="Two words",
        start_us=1000000,
        end_us=3000000,
        style=TextStyle(animation=animation, duration_ms=320),
    )
    ass = build_ass(
        resolve_text(Timeline(text=(element,))), Resolution(width=720, height=1280)
    )
    assert tag in ass
    assert ass.count("Dialogue:") == 1
    assert "0:00:01.00,0:00:03.00" in ass
    if animation != "none":
        assert "320" in ass


def test_storyboard_preserves_untouched_layers_and_native_title_clock(tmp_path):
    project = ProjectStore(tmp_path).create("Sunrise", ProjectSettings())

    def shot(title, seconds):
        return BoardScene(
            tool="FFmpeg",
            template="hero-introduction",
            options=TemplateOptions(title=title, duration_us=seconds * 1000000),
        )

    def assemble(project, title, seconds):
        board = Storyboard(
            target_duration_us=(seconds + 3) * 1000000,
            scenes=(shot(title, seconds), shot("Horizon", 3)),
        )
        return project.model_copy(
            update={
                "timeline": edit_scenes(
                    project, Assemble(operation="assemble", storyboard=board)
                )
            }
        )

    first = assemble(project, "Daybreak", 3)
    edited = assemble(first, "Sunrise", 4)
    assert first.timeline.scenes[1].layers == edited.timeline.scenes[1].layers
    assert edited.timeline.scenes[1].start_us == 4000000
    plan = build_plan(edited)
    assert plan.motion is None
    assert plan.segments[-1].end_frame == 210
    assert [cue.text for cue in plan.text] == ["Sunrise", "Horizon"]


@pytest.mark.parametrize("framing", ["fit", "fill", "split"])
def test_per_format_layout_retains_zoom(tmp_path, framing):
    clip = Clip(
        asset_id=uuid4(), timeline_start_us=0, source_start_us=0, source_end_us=16000000
    )
    timeline = Timeline(
        tracks=(Track(name="Video", clips=(clip,)),),
        camera=(CameraEffect(clip_id=clip.id, start_us=0, end_us=16000000),),
    )
    project = (
        ProjectStore(tmp_path)
        .create("Example", ProjectSettings())
        .model_copy(update={"timeline": timeline})
    )
    edit = Treatment(punch=Punch(offset_us=5000000, zoom=1.4, attack_ms=120))
    project = project.model_copy(update={"timeline": edit.apply(project)})
    projected = apply_layout(project, "16:9", OutputLayout(framing=framing))
    assert max(key.zoom for key in projected.timeline.camera[0].keyframes) == 1.4

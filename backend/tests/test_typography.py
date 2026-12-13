import shutil
import subprocess
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from reelio_core.cut import (
    AddClip,
    DeleteClip,
    MoveClip,
    SplitClip,
    TrimClip,
    apply_cut,
)
from reelio_core.errors import InvalidEdit, UnsupportedExport
from reelio_core.models import (
    MediaAsset,
    Project,
    ProjectSettings,
    Resolution,
    TextElement,
    TextStyle,
    TimedText,
    Timeline,
    WordTiming,
)
from reelio_core.typography import (
    TextOccurrence,
    add_text,
    caption_style,
    edit_text,
    generate_captions,
    resolve_text,
)
from reelio_render.ffmpeg import build_plan, render_mp4
from reelio_render.subtitles import ass_escape, build_ass
from reelio_transcribe.worker import parse_segments, seconds_us


def sample_words():
    return (
        WordTiming(text="Hola", start_us=100_000, end_us=400_000),
        WordTiming(text="mundo", start_us=400_000, end_us=800_000),
    )


def project_with(asset, **settings):
    now = datetime.now(UTC)
    return Project(
        name="Captions",
        created_at=now,
        updated_at=now,
        assets=(asset,),
        settings=ProjectSettings(**settings),
    )


def test_transcription_rounding_and_segment_word_normalization():
    assert seconds_us(0.0000005) == 1 and seconds_us(-0.1) == 0
    with pytest.raises(ValueError):
        seconds_us(float("nan"))
    source = [
        SimpleNamespace(
            start=0.1000005,
            end=1.08,
            text="  Hola mundo ",
            words=[
                SimpleNamespace(start=0.0, end=0.45, word=" Hola"),
                SimpleNamespace(start=0.45, end=1.05, word=" mundo"),
                SimpleNamespace(start=0.9, end=1, word=" unexpected"),
            ],
        ),
        SimpleNamespace(start=1, end=1, text="invalid", words=[]),
    ]
    (segment,) = parse_segments(source, 1_000_000)
    assert (segment.start_us, segment.end_us) == (100_001, 1_000_000)
    assert segment.words[0].start_us == segment.start_us
    assert segment.words[-1].end_us == segment.end_us
    assert [word.text for word in segment.words] == ["Hola", "mundo"]


def test_schema_defaults_validation_and_presets():
    assert Timeline.model_validate_json(
        '{"schema_version":1,"tracks":[]}'
    ).model_dump() == {
        "schema_version": 1,
        "tracks": (),
    }
    for changes in (
        {"end_us": 0},
        {"start_us": 1.1},
        {"text": "a\x00b"},
        {"style": {"font_family": "Bad,Font"}},
        {"style": {"opacity": 101}},
        {"style": {"colour": "#12zzff"}},
        {"style": {"effect": "karaoke"}},
    ):
        with pytest.raises(ValidationError):
            TextElement.model_validate(
                {"text": "Hola", "start_us": 0, "end_us": 100, **changes}
            )
    result = caption_style("keyword_highlight", 61, "#01FACC", ("mundo",))
    assert result.effect == "highlight" and result.font_size == 61
    assert result.accent == "#01FACC" and result.keywords == ("mundo",)
    assert caption_style("keyword_highlight").font_size != 61


def test_linked_captions_follow_trim_split_move_repeat_and_delete():
    asset = MediaAsset(filename="speech.mp4", kind="video", duration_us=1_500_000)
    project = project_with(asset)

    def cut(command):
        nonlocal project
        project = project.model_copy(update={"timeline": apply_cut(project, command)})

    def ranges():
        return [
            (cue.start_us, cue.end_us, cue.text)
            for cue in resolve_text(project.timeline)
        ]

    segment = TimedText(
        text="Hola mundo", start_us=100_000, end_us=800_000, words=sample_words()
    )
    text_only = generate_captions(
        project, asset.id, (segment,), caption_style("karaoke"), False
    )
    project = project.model_copy(update={"timeline": text_only})
    assert not ranges()
    cut(AddClip(asset_id=asset.id, timeline_start_us=100_000))
    cut(AddClip(asset_id=asset.id, timeline_start_us=2_000_000))
    original, repeated = project.timeline.tracks[0].clips
    assert ranges() == [
        (200_000, 900_000, "Hola mundo"),
        (2_100_000, 2_800_000, "Hola mundo"),
    ]
    cut(TrimClip(clip_id=original.id, source_start_us=250_000, source_end_us=900_000))
    assert ranges()[0] == (100_000, 650_000, "Hola mundo")
    cut(SplitClip(clip_id=original.id, timeline_time_us=250_000))
    assert ranges()[:2] == [(100_000, 250_000, "Hola"), (250_000, 650_000, "mundo")]
    right = project.timeline.tracks[0].clips[1]
    cut(MoveClip(clip_id=right.id, timeline_start_us=1_000_000))
    assert ranges()[1] == (1_000_000, 1_400_000, "mundo")
    cut(DeleteClip(clip_id=repeated.id, operation="ripple_delete"))
    assert len(ranges()) == 2 and project.timeline.text == text_only.text
    cut(DeleteClip(clip_id=original.id))
    cut(DeleteClip(clip_id=right.id))
    assert not ranges() and project.timeline.text == text_only.text


def test_text_correction_preserves_synchronization_but_clears_word_timing():
    asset = MediaAsset(filename="speech.mp4", kind="video", duration_us=1_000_000)
    project = project_with(asset)
    caption = TextElement(
        asset_id=asset.id,
        text="Hola mundo",
        start_us=100_000,
        end_us=800_000,
        style=caption_style("karaoke"),
        words=sample_words(),
    )
    project = project.model_copy(update={"timeline": add_text(project, caption)})
    (changed,) = edit_text(project, caption.id, {"text": "Hola a todos"}).text
    assert changed.asset_id == asset.id and changed.id == caption.id
    assert changed.words == () and changed.style.effect == "none"
    with pytest.raises(InvalidEdit, match="word timings"):
        edit_text(
            project.model_copy(update={"timeline": Timeline(text=(changed,))}),
            changed.id,
            {"style": caption_style("karaoke")},
        )


def test_ass_uses_safe_literal_unicode_and_distinct_timed_effects():
    text = r"Ångström {\pos(0,0)} \N" + "\n再见"
    assert "\n" not in ass_escape(text)
    assert r"{\pos(0,0)}" not in ass_escape(text)
    assert r"\N再见" in ass_escape(text)
    title = TextOccurrence(
        element_id="755bcda0-0c53-409f-91fc-946d20ec74b4",
        text=text,
        start_us=0,
        end_us=700_000,
        style=caption_style("podcast"),
    )
    caption = TextOccurrence(
        element_id=title.element_id,
        text="Hola mundo",
        start_us=100_000,
        end_us=800_000,
        words=sample_words(),
        style=caption_style("keyword_highlight", keywords=("mundo",)),
    )
    ass = build_ass((title, caption), Resolution(width=320, height=180))
    assert "Ångström" in ass and "再见" in ass
    assert r"{\pos(160,162)}" in ass and r"{\pos(0,0)}" not in ass
    assert "0:00:00.40,0:00:00.80" in ass
    assert r"{\1c&H5CD6FF&}mundo" in ass
    assert r"{\1c&H5CD6FF&}Hola" not in ass


@pytest.mark.parametrize("layout", ["source", "camera", "split"])
def test_caption_export_changes_only_active_frames_and_keeps_audio(
    tmp_path, ffprobe, monkeypatch, layout
):
    from reelio_core.camera_models import CameraEffect, Transform
    from reelio_core.probe import probe_media
    from reelio_render import ffmpeg as pipeline

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg is required for subtitle integration.")
    filters = subprocess.check_output(
        [ffmpeg, "-hide_banner", "-filters"], text=True, timeout=10
    )
    encoders = subprocess.check_output(
        [ffmpeg, "-hide_banner", "-encoders"], text=True, timeout=10
    )
    if "ass " not in filters or "libx264 " not in encoders:
        pytest.skip("FFmpeg needs libass and libx264 for subtitle export.")
    source, output = tmp_path / "source.mp4", tmp_path / "output.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=320x180:r=30:d=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:d=1",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            str(source),
        ],
        check=True,
        timeout=10,
    )
    data = source.read_bytes()
    asset = probe_media(source, source.name, ffprobe)
    project = project_with(asset, resolution=Resolution(width=320, height=180))
    project = project.model_copy(
        update={
            "timeline": apply_cut(
                project, AddClip(asset_id=asset.id, source_end_us=1_000_000)
            )
        }
    )
    late = TextElement(text="Too late", start_us=1_000_000, end_us=2_000_000)
    with pytest.raises(UnsupportedExport, match="extends beyond"):
        build_plan(project.model_copy(update={"timeline": add_text(project, late)}))
    title = TextElement(
        text=r"Été {\pos(1,1)}",
        start_us=200_000,
        end_us=750_000,
        style=TextStyle(font_family="Missing Reelio Test Font", font_size=96, y=86),
    )
    project = project.model_copy(update={"timeline": add_text(project, title)})
    clip = project.timeline.tracks[0].clips[0]
    if layout == "camera":
        camera = CameraEffect(
            clip_id=clip.id,
            start_us=0,
            end_us=1_000_000,
            transform=Transform(zoom=1.2),
        )
        project = project.model_copy(
            update={
                "timeline": project.timeline.model_copy(update={"camera": (camera,)})
            }
        )
    if layout == "split":
        project = project.model_copy(
            update={
                "timeline": apply_cut(
                    project, SplitClip(clip_id=clip.id, timeline_time_us=500_000)
                )
            }
        )

    commands = []
    run = pipeline._run

    def record(executable, arguments, *args, **kwargs):
        commands.append(arguments)
        return run(executable, arguments, *args, **kwargs)

    monkeypatch.setattr(pipeline, "_run", record)
    plan = build_plan(project)
    render_mp4(plan, lambda _: source, output, ffmpeg)
    assert plan.text
    codecs = [args[args.index("-c:v") + 1] for args in commands if "-c:v" in args]
    assert codecs == (["libx264"] * 3 if layout == "split" else ["libx264", "copy"])

    def frame(at):
        return subprocess.check_output(
            [
                ffmpeg,
                "-v",
                "error",
                "-ss",
                at,
                "-i",
                str(output),
                "-frames:v",
                "1",
                "-pix_fmt",
                "rgb24",
                "-threads",
                "1",
                "-f",
                "rawvideo",
                "-",
            ],
            timeout=10,
        )

    assert max(frame("0.05")) < 30
    active = frame("0.40")
    assert max(active[: 320 * 3 * 30]) < 30
    assert max(active[320 * 3 * 90 :]) > 180
    assert max(frame("0.60")) > 180
    assert max(frame("0.85")) < 30
    exported = probe_media(output, output.name, ffprobe)
    assert exported.audio_codec == "aac" and exported.video_codec == "h264"
    assert source.read_bytes() == data

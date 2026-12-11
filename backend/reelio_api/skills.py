import os
import re
import subprocess
from fractions import Fraction
from threading import Event
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict

from reelio_core.audio import (
    SoundDesign,
    add_effects,
    picture_span,
    replace_track,
    source_length,
)
from reelio_core.audio_models import (
    AudioClip,
    AudioMix,
    AudioTrack,
    Ducking,
    Enhancement,
)
from reelio_core.camera import output_resolution
from reelio_core.camera_models import CameraEffect, TrackingSettings, Unit
from reelio_core.cut import AddClip, DeleteClip, apply_cut_batch, clip_end
from reelio_core.errors import EditConflict, InvalidEdit
from reelio_core.models import Colour, Project, Timeline
from reelio_core.motion import PRESETS, add_motion, make_preset
from reelio_core.motion_models import Keyframe, MotionProperties, MotionText, Transform
from reelio_core.resources import heavy_work
from reelio_core.scene import ApplyTemplate
from reelio_core.scene_models import TemplateOptions
from reelio_core.typography import caption_style, generate_captions
from reelio_core.visual import copy_clip_visual, retain_visual
from reelio_core.visual_models import ElementDepth, VisualMask
from reelio_render.control import RenderControl
from reelio_render.visual_analysis import sample_visuals
from reelio_transcribe.jobs import TranscriptionStatus
from reelio_transcribe.models import TranscriptionOptions

from .camera import PresetOptions, preset_timeline
from .editing import RevisionRequest
from .projects import Store
from .scene import SceneRequest, commit_scene_edit
from .security import editor_request
from .typography import Jobs
from .visual import (
    DepthEdit,
    PresetEdit,
    edit_visual,
    preset_settings,
    settings_of,
    visual_timeline,
)

router = APIRouter(prefix="/api/projects/{project_id}/skills", tags=["skills"])
Skill = Literal[
    "clean-cut",
    "caption-studio",
    "podcast-polish",
    "cinematic-intro",
    "product-showcase",
]
SKILLS: dict[Skill, str] = {
    "clean-cut": "Remove long silent sections from a single primary video clip.",
    "caption-studio": "Use local speech recognition and apply styled, source-linked captions.",
    "podcast-polish": "Remove long pauses and add captions and an opening lower third, as one edit.",
    "cinematic-intro": "Add an animated title over the beginning of the primary video.",
    "product-showcase": "Add an imported still and animated feature text over the primary video.",
}


class SkillAudioOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    music_asset_id: UUID | None = None
    sound_effects: bool = True


class SkillCameraOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intensity: Unit = 0.3
    tracking: TrackingSettings | None = None


class SkillVisualOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intensity: Unit = 0.5
    mask: VisualMask | None = None
    background_blur: bool = False
    behind: ElementDepth | None = None


class SkillRequest(RevisionRequest):
    audio: SkillAudioOptions | None = None
    camera: SkillCameraOptions | None = None
    visual: SkillVisualOptions | None = None
    asset_id: UUID | None = None
    image_id: UUID | None = None
    transcript_id: UUID | None = None
    allow_download: bool = False
    scene: TemplateOptions | None = None
    title: MotionText = ""
    accent: Colour = "#8875F5"


class SkillResult(BaseModel):
    revision: int
    message: str
    transcription: TranscriptionStatus | None = None


def speech_ranges(
    log: str, start: int, end: int, minimum: int
) -> list[tuple[int, int]]:
    cursor = start
    silent_start = None
    kept = []
    for kind, value in re.findall(r"silence_(start|end): (-?\d+(?:\.\d+)?)", log):
        point = min(end, max(start, round(float(value) * 1_000_000) + start))
        if kind == "start":
            silent_start = point
        elif silent_start is not None:
            boundary = min(end, silent_start + 90_000)
            if boundary - cursor >= minimum:
                kept.append((cursor, boundary))
            cursor = max(cursor, point - 90_000)
            silent_start = None
    final = end if silent_start is None else min(end, silent_start + 90_000)
    if final - cursor >= minimum:
        kept.append((cursor, final))
    return kept


def clean_cut(project: Project, store: Store) -> Timeline:
    timeline = project.timeline
    if len(timeline.tracks) != 1 or len(timeline.tracks[0].clips) != 1:
        raise InvalidEdit(
            "Clean Cut currently requires a single video clip on the timeline."
        )
    if (
        timeline.motion
        or timeline.transitions
        or any(text.asset_id is None for text in timeline.text)
    ):
        raise InvalidEdit(
            "Apply Clean Cut before adding timeline-positioned titles, graphics or transitions."
        )
    clip = timeline.tracks[0].clips[0]
    if timeline.audio and clip.id in timeline.audio.detached:
        raise InvalidEdit("Clean Cut requires source audio attached to the video clip.")
    asset = next(asset for asset in project.assets if asset.id == clip.asset_id)
    if asset.kind != "video" or not asset.has_audio:
        raise InvalidEdit("Choose a video with source audio for silence detection.")
    if not heavy_work.acquire(blocking=False):
        raise EditConflict(
            "Reelio is processing media. Try again when the current job finishes."
        )
    try:
        duration = (clip.source_end_us - clip.source_start_us) / 1_000_000
        with store.media_path(project.id, clip.asset_id).open("rb") as media:
            control = RenderControl("eco", Event())
            result = subprocess.run(
                control.command(
                    [
                        os.environ.get("REELIO_FFMPEG", "ffmpeg"),
                        "-nostdin",
                        "-hide_banner",
                        "-loglevel",
                        "info",
                        "-threads",
                        "1",
                        "-ss",
                        str(clip.source_start_us / 1_000_000),
                        "-protocol_whitelist",
                        "fd",
                        "-format_whitelist",
                        "mov,matroska,ogg",
                        "-i",
                        "fd:",
                        "-t",
                        str(duration),
                        "-map",
                        "0:a:0",
                        "-vn",
                        "-sn",
                        "-dn",
                        "-af",
                        f"atrim=end={duration},silencedetect=noise=-35dB:d=0.45",
                        "-f",
                        "null",
                        "-",
                    ]
                ),
                stdin=media,
                capture_output=True,
                timeout=60,
                check=False,
                text=True,
            )
        if result.returncode:
            raise InvalidEdit("FFmpeg could not analyze this source audio.")
    except subprocess.TimeoutExpired as error:
        raise InvalidEdit(
            "Silence analysis took too long. Try a shorter clip."
        ) from error
    except OSError as error:
        raise InvalidEdit(
            "Silence analysis requires a working FFmpeg installation."
        ) from error
    finally:
        heavy_work.release()

    rate = project.settings.frame_rate
    minimum = max(
        125_000, round(Fraction(2_000_000 * rate.denominator, rate.numerator))
    )
    ranges = speech_ranges(
        result.stderr, clip.source_start_us, clip.source_end_us, minimum
    )
    if not ranges:
        raise InvalidEdit(
            "No usable audio sections were detected. The timeline was kept."
        )
    if ranges == [(clip.source_start_us, clip.source_end_us)]:
        return timeline
    if len(ranges) > 49:
        raise InvalidEdit(
            "This clip has too many pauses for one edit. Analyze a shorter clip."
        )
    edits = [DeleteClip(operation="delete", clip_id=clip.id)]
    cursor = clip.timeline_start_us
    for start, end in ranges:
        edits.append(
            AddClip(
                operation="add",
                asset_id=asset.id,
                source_start_us=start,
                source_end_us=end,
                timeline_start_us=cursor,
                track_id=timeline.tracks[0].id,
            )
        )
        cursor += end - start
    cleaned = apply_cut_batch(project, tuple(edits))
    original = next((item for item in timeline.camera if item.clip_id == clip.id), None)
    if original:
        inherited = tuple(
            original.model_copy(update={"clip_id": updated.id, "id": uuid4()})
            for updated in cleaned.tracks[0].clips
        )
        cleaned = Timeline.model_validate(
            {**dict(cleaned), "camera": (*cleaned.camera, *inherited)}
        )
    if timeline.visual:
        derived = tuple(item.id for item in cleaned.tracks[0].clips)
        inherited = copy_clip_visual(timeline.visual, clip.id, derived)
        settings = retain_visual(
            timeline.model_copy(update={"visual": inherited}), cleaned.tracks[0].clips
        )
        cleaned = Timeline.model_validate({**dict(cleaned), "visual": settings})
    return cleaned


def skill_audio(
    project: Project, timeline: Timeline, skill: Skill, options: SkillAudioOptions
) -> Timeline:
    if skill == "caption-studio":
        return timeline
    mix = timeline.audio or AudioMix()
    if skill in ("clean-cut", "podcast-polish"):
        mix = mix.model_copy(update={"source_cut_fade_us": 7_000})
    if skill == "podcast-polish":
        mix = mix.model_copy(
            update={
                "source_enhancement": Enhancement(
                    normalize=True, denoise=True, compress=True
                )
            }
        )
    if skill in ("cinematic-intro", "product-showcase") and options.sound_effects:
        mix = add_effects(timeline, mix, SoundDesign(operation="sound_design"))
    if (
        skill in ("podcast-polish", "cinematic-intro", "product-showcase")
        and options.music_asset_id
    ):
        size = source_length(project, options.music_asset_id)
        duration = picture_span(timeline)
        track = AudioTrack(
            name="Skill music",
            role="music",
            gain_db=-18,
            clips=(
                AudioClip(
                    asset_id=options.music_asset_id,
                    source_end_us=min(size, duration),
                    duration_us=duration if 50_000 <= size < duration else None,
                    fade_in_us=min(
                        300_000, min(duration, size if size < 50_000 else duration) // 4
                    ),
                    fade_out_us=min(
                        750_000, min(duration, size if size < 50_000 else duration) // 4
                    ),
                ),
            ),
        )
        mix = replace_track(mix, track)
        if skill == "podcast-polish":
            mix = mix.model_copy(update={"ducking": Ducking(music_track_id=track.id)})
    return Project.model_validate(
        {**dict(project), "timeline": timeline.model_copy(update={"audio": mix})}
    ).timeline


def skill_visual(project, timeline, skill, options, store, source_clip):
    source = project.model_copy(update={"timeline": timeline})
    clips = timeline.tracks[0].clips
    if skill == "clean-cut":
        analysis = sample_visuals(
            store.media_path(project.id, source_clip.asset_id),
            source_clip.source_start_us,
            source_clip.source_end_us,
            "eco",
        )
        from .visual import GradeEdit

        controls = analysis.suggested.model_copy(
            update={
                field: getattr(analysis.suggested, field) * options.intensity
                for field in type(analysis.suggested).model_fields
                if field != "schema_version"
            }
        )
        for clip in clips:
            timeline = edit_visual(
                source,
                GradeEdit(operation="grade", clip_id=clip.id, controls=controls),
                store,
            )
            source = source.model_copy(update={"timeline": timeline})
        return timeline

    visual = settings_of(source)
    recipe = {
        "caption-studio": "soft-documentary",
        "podcast-polish": "cinematic-portrait",
        "cinematic-intro": "film-look",
        "product-showcase": "clean-product",
    }[skill]
    targets = tuple(clip for clip in clips if clip.asset_id == source_clip.asset_id)
    if skill == "product-showcase":
        assets = {item.id: item for item in project.assets}
        targets = tuple(clip for clip in clips if assets[clip.asset_id].kind == "video")
    if skill == "cinematic-intro":
        targets = targets[:1]
    if options.mask and options.mask.clip_id != source_clip.id:
        raise InvalidEdit("The skill mask must target the selected source clip.")
    for clip in targets:
        mask = (
            options.mask.model_copy(update={"clip_id": clip.id})
            if options.mask
            else None
        )
        visual = preset_settings(
            source,
            visual,
            PresetEdit(
                operation="preset",
                preset=recipe,
                clip_id=clip.id,
                intensity=options.intensity,
                mask=mask,
                duration_us=3_000_000 if skill == "cinematic-intro" else None,
            ),
        )
        if options.background_blur and any(
            item.clip_id == clip.id for item in visual.masks
        ):
            visual = preset_settings(
                source,
                visual,
                PresetEdit(
                    operation="preset",
                    preset="background-blur",
                    clip_id=clip.id,
                    intensity=options.intensity,
                ),
            )
    if options.background_blur and not any(
        item.clip_id in {clip.id for clip in targets} for item in visual.masks
    ):
        raise InvalidEdit(
            "Configure a foreground mask on the selected clip for background blur."
        )
    timeline = visual_timeline(source, visual)
    if options.behind:
        timeline = edit_visual(
            source.model_copy(update={"timeline": timeline}),
            DepthEdit(operation="depth", element=options.behind),
            store,
        )
    return timeline


@router.post("/{skill}")
def apply_skill(
    project_id: UUID,
    skill: Skill,
    body: SkillRequest,
    store: Store,
    jobs: Jobs,
    request: Request,
) -> SkillResult:
    if body.allow_download and not editor_request(request):
        raise InvalidEdit("Approve model installation from the Reelio editor.")
    project = store.export_snapshot(project_id, body.revision)
    clips = project.timeline.tracks[0].clips if project.timeline.tracks else ()
    assets = {asset.id: asset for asset in project.assets}
    video_clips = tuple(clip for clip in clips if assets[clip.asset_id].kind == "video")
    if body.scene is not None or (
        not video_clips and skill in ("cinematic-intro", "product-showcase")
    ):
        if skill not in ("cinematic-intro", "product-showcase"):
            raise InvalidEdit(
                "This skill requires picture footage and does not accept scene options."
            )
        if body.camera or body.visual or body.audio:
            raise InvalidEdit(
                "Apply the optional clip treatments after constructing the scene. Use a scene audio layer for music."
            )
        options = body.scene or TemplateOptions(
            title=body.title, assets=(body.image_id,) if body.image_id else ()
        )
        if skill == "product-showcase" and not options.assets:
            raise InvalidEdit("Capture or import a screen for Product Showcase.")
        if not options.title.strip():
            raise InvalidEdit("Enter a title for this skill.")
        state = commit_scene_edit(
            project_id,
            SceneRequest(
                revision=body.revision,
                edit=ApplyTemplate(
                    operation="template",
                    template="browser-walkthrough"
                    if skill == "product-showcase"
                    else "hero-introduction",
                    options=options,
                ),
            ),
            store,
        )
        return SkillResult(revision=state.revision, message="Editable scene created.")
    if not video_clips:
        raise InvalidEdit(
            "Add a video clip to the primary timeline before applying this skill."
        )
    first = min(video_clips, key=lambda clip: clip.timeline_start_us)
    visual_target = first
    captions = skill in ("caption-studio", "podcast-polish")
    transcript = None
    if captions:
        asset_id = body.asset_id or first.asset_id
        if not any(clip.asset_id == asset_id for clip in video_clips):
            raise InvalidEdit("Choose a video asset that is on the primary timeline.")
        visual_target = next(clip for clip in video_clips if clip.asset_id == asset_id)
        if skill == "podcast-polish" and (
            len(clips) != 1 or first.asset_id != asset_id
        ):
            raise InvalidEdit(
                "Podcast Polish currently requires a single video clip on the primary timeline."
            )
        if body.transcript_id is None:
            job = jobs.start(
                store,
                project_id,
                asset_id,
                TranscriptionOptions(allow_download=body.allow_download),
            )
            return SkillResult(
                revision=body.revision,
                message="Transcribing source audio",
                transcription=job,
            )
        transcript = jobs.load(store, project_id, body.transcript_id)
        if transcript.asset_id != asset_id:
            raise InvalidEdit("The transcript belongs to a different source video.")

    timeline = (
        clean_cut(project, store)
        if skill in ("clean-cut", "podcast-polish")
        else project.timeline
    )
    source = project.model_copy(update={"timeline": timeline})
    if transcript is not None:
        style = caption_style("podcast" if skill == "podcast-polish" else "bold")
        timeline = generate_captions(
            source, transcript.asset_id, transcript.segments, style, replace=True
        )
        source = source.model_copy(update={"timeline": timeline})
    if skill in ("cinematic-intro", "product-showcase", "podcast-polish"):
        first = min(
            source.timeline.tracks[0].clips, key=lambda clip: clip.timeline_start_us
        )
        start, end = (
            first.timeline_start_us,
            min(clip_end(first), first.timeline_start_us + 3_000_000),
        )
        preset = {
            "cinematic-intro": "cinematic_title",
            "product-showcase": "product_feature_card",
            "podcast-polish": "minimal_lower_third",
        }[skill]
        title = body.title.strip()
        if not title and skill != "podcast-polish":
            raise InvalidEdit("Enter a title for this skill.")
        props = PRESETS[preset][4].model_copy(
            update={"text": title or "Podcast", "accent": body.accent}
        )
        resolution = output_resolution(
            project.settings.resolution, timeline.output_aspect_ratio
        )
        if resolution.height > resolution.width:
            portrait_font_size = {
                "cinematic-intro": 34,
                "product-showcase": 26,
                "podcast-polish": 28,
            }
            props = props.model_copy(update={"font_size": portrait_font_size[skill]})
        if skill == "product-showcase":
            image = assets.get(body.image_id)
            if image is None or image.kind != "image":
                raise InvalidEdit(
                    "Import and select a still image for Product Showcase."
                )
            logo = make_preset(
                "logo_reveal",
                start,
                end,
                properties=MotionProperties(image_asset_id=image.id),
                transform=Transform(x=28, width=44, height=58),
            )
            if body.camera:
                logo = logo.model_copy(
                    update={
                        "keyframes": (
                            Keyframe(property="scale", offset_us=0, value=1),
                            Keyframe(
                                property="scale",
                                offset_us=end - start,
                                value=1 + body.camera.intensity * 0.16,
                                easing="ease_in_out",
                            ),
                        )
                    }
                )
            timeline = add_motion(source, logo)
            source = source.model_copy(update={"timeline": timeline})
            props = props.model_copy(update={"subtitle": ""})
        element = make_preset(
            preset,
            start,
            end,
            properties=props,
            transform=Transform(x=74, width=44, height=29)
            if skill == "product-showcase"
            else None,
            layer=1 if skill == "product-showcase" else 0,
        )
        timeline = add_motion(source, element)
    if body.audio:
        try:
            timeline = skill_audio(project, timeline, skill, body.audio)
        except ValueError as error:
            raise InvalidEdit(
                "The skill's audio settings exceed the project limits."
            ) from error
    if body.camera:
        source = project.model_copy(update={"timeline": timeline})
        if skill in ("clean-cut", "caption-studio"):
            current = {item.clip_id for item in timeline.camera}
            framing = tuple(
                CameraEffect(
                    clip_id=clip.id,
                    start_us=clip.source_start_us,
                    end_us=clip.source_end_us,
                    framing="fit",
                    safe_margin=0.15,
                )
                for clip in timeline.tracks[0].clips
                if clip.id not in current and assets[clip.asset_id].kind == "video"
            )
            timeline = Timeline.model_validate(
                {**dict(timeline), "camera": (*timeline.camera, *framing)}
            )
        else:
            preset = {
                "podcast-polish": "dynamic-podcast",
                "cinematic-intro": "cinematic-push-in",
                "product-showcase": "product-focus",
            }[skill]
            try:
                timeline = preset_timeline(
                    source,
                    first.id,
                    PresetOptions(
                        preset=preset,
                        intensity=body.camera.intensity,
                        tracking=body.camera.tracking,
                    ),
                    store.media_path(project_id, first.asset_id)
                    if skill == "podcast-polish"
                    else None,
                )
            except ValueError as error:
                raise InvalidEdit(
                    "The skill camera settings exceed the project limits."
                ) from error
    if body.visual:
        try:
            timeline = skill_visual(
                project, timeline, skill, body.visual, store, visual_target
            )
        except ValueError as error:
            raise InvalidEdit(
                "The skill visual options exceed the project limits."
            ) from error
    state = store.edit_timeline(project_id, body.revision, lambda _project: timeline)
    return SkillResult(
        revision=state.revision,
        message="Skill applied. Undo from the timeline."
        if state.revision != body.revision
        else "No long pauses found.",
    )

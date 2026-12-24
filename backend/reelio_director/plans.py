from collections import Counter
from math import ceil
from typing import Annotated, Literal
from uuid import UUID, uuid4, uuid5

from pydantic import Field, ValidationError, model_validator

from reelio_api.camera import ApplyPreset as CameraPreset
from reelio_api.camera import CameraOperation, edit_camera
from reelio_api.visual import AutoGrade, VisualEdit, edit_visual
from reelio_clipping.models import (
    AnalysisRequest,
    CandidateRequest,
    Output,
)
from reelio_clipping.models import (
    Style as ClippingStyle,
)
from reelio_core.audio import AddAudio, AudioOperation, SoundDesign, apply_audio
from reelio_core.audio_models import AudioMix, Ducking, Enhancement
from reelio_core.camera import output_resolution
from reelio_core.camera_models import CameraEffect, CameraKeyframe
from reelio_core.cut import (
    AddClip,
    CutOperation,
    apply_cut,
    clip_end,
    ordered_clips,
    validate_no_overlaps,
)
from reelio_core.errors import InvalidEdit, ProjectError
from reelio_core.models import (
    Project,
    ProjectSettings,
    TextElement,
    TextStyle,
    TimedText,
    Timeline,
)
from reelio_core.motion import (
    add_motion,
    add_transition,
    delete_motion,
    edit_motion,
    make_preset,
)
from reelio_core.motion_models import (
    MotionElement,
    MotionPatch,
    MotionProperties,
    Transform,
    Transition,
)
from reelio_core.scene import (
    BuildBoard,
    SceneEdit,
    SetBoard,
    SetBrand,
    edit_scenes,
    make_scene,
    timeline_end,
)
from reelio_core.scene_models import Storyboard, TemplateOptions
from reelio_core.schema import SchemaV1, Timestamp
from reelio_core.typography import (
    add_text,
    delete_text,
    edit_text,
    generate_captions,
    resolve_text,
)
from reelio_core.visual import color_preset
from reelio_core.visual_models import (
    ColorControls,
    Grade,
    VisualEffect,
    VisualMask,
    VisualSettings,
)
from reelio_render.control import Mode
from reelio_render.ffmpeg import build_plan
from reelio_render.segmentation import model_available

from .models import (
    Compatibility,
    CreativeBrief,
    Finding,
    Format,
    Profile,
    ShortText,
    Unit,
    Workflow,
)
from .reference import compatibility


class Cut(SchemaV1):
    kind: Literal["cut"] = "cut"
    edit: CutOperation


class Audio(SchemaV1):
    kind: Literal["audio"] = "audio"
    edit: AudioOperation


class Camera(SchemaV1):
    kind: Literal["camera"] = "camera"
    edit: CameraOperation


class Visual(SchemaV1):
    kind: Literal["visual"] = "visual"
    edit: VisualEdit


class Scene(SchemaV1):
    kind: Literal["scene"] = "scene"
    edit: SceneEdit


class Text(SchemaV1):
    kind: Literal["text"] = "text"
    operation: Literal["add", "edit", "delete"] = "add"
    element: TextElement | None = None
    target_id: UUID | None = None

    @model_validator(mode="after")
    def target(self):
        if (
            self.operation != "delete"
            and self.element is None
            or self.operation == "delete"
            and self.target_id is None
        ):
            raise ValueError("Supply text data for add and edit, or an ID for delete.")
        return self


class Captions(SchemaV1):
    kind: Literal["captions"] = "captions"
    transcript_id: UUID
    asset_id: UUID
    style: TextStyle = Field(default_factory=TextStyle)
    replace: bool = False
    density: Literal["sparse", "balanced", "dense"] | None = None


class Motion(SchemaV1):
    kind: Literal["motion"] = "motion"
    operation: Literal["add", "edit", "delete"] = "add"
    element: MotionElement | None = None
    target_id: UUID | None = None
    patch: MotionPatch | None = None

    @model_validator(mode="after")
    def target(self):
        if self.operation == "add" and self.element is None:
            raise ValueError("Supply a motion element to add.")
        if self.operation != "add" and (
            self.target_id is None or (self.operation == "edit" and self.patch is None)
        ):
            raise ValueError("Supply a target and patch for a motion edit.")
        return self


class Style(SchemaV1):
    kind: Literal["style"] = "style"
    profile: Profile


class StoryboardAction(SchemaV1):
    kind: Literal["storyboard"] = "storyboard"
    storyboard: Storyboard
    replace_scenes: bool = False


class Refinement(SchemaV1):
    kind: Literal["refinement"] = "refinement"
    caption_size: Annotated[int, Field(strict=True, ge=8, le=180)] | None = None
    zoom_intensity: Unit | None = None
    music_gain_db: Annotated[float, Field(ge=-60, le=18)] | None = None


class BriefTreatment(SchemaV1):
    kind: Literal["brief-treatment"] = "brief-treatment"


Edit = Annotated[
    Cut
    | Audio
    | Camera
    | Visual
    | Scene
    | Text
    | Captions
    | Motion
    | Style
    | StoryboardAction
    | Refinement
    | BriefTreatment,
    Field(discriminator="kind"),
]


class EditAction(SchemaV1):
    kind: Literal["edit"] = "edit"
    operations: Annotated[tuple[Edit, ...], Field(min_length=1, max_length=40)]


class RenderAction(SchemaV1):
    kind: Literal["preview", "export"]
    mode: Mode = "eco"
    short_stage: UUID | None = None
    short_index: Annotated[int, Field(strict=True, ge=0, le=39)] = 0
    inspect: bool = True


class ShortsAction(SchemaV1):
    kind: Literal["podcast-shorts"] = "podcast-shorts"
    analysis: AnalysisRequest
    candidates: CandidateRequest = Field(
        default_factory=lambda: CandidateRequest(revision=0, limit=3)
    )
    output: Output = Field(default_factory=Output)
    style: ClippingStyle | None = None
    export_batch: bool = False


class Stage(SchemaV1):
    id: UUID = Field(default_factory=uuid4)
    title: Annotated[str, Field(min_length=1, max_length=100)]
    depends_on: Annotated[tuple[UUID, ...], Field(max_length=11)] = ()
    approval: bool = False
    expected: ShortText = ""
    action: Annotated[
        EditAction | RenderAction | ShortsAction, Field(discriminator="kind")
    ]


class Plan(SchemaV1):
    id: UUID = Field(default_factory=uuid4)
    project_id: UUID
    target_revision: Timestamp
    brief: CreativeBrief
    workflow: Workflow | None = None
    profile_id: UUID | None = None
    stages: Annotated[tuple[Stage, ...], Field(min_length=1, max_length=12)]
    validate_render: bool = True

    @model_validator(mode="after")
    def dependencies(self):
        earlier = set()
        shorts = set()
        for stage in self.stages:
            if (
                stage.id in earlier
                or len(set(stage.depends_on)) != len(stage.depends_on)
                or not set(stage.depends_on) <= earlier
            ):
                raise ValueError(
                    "Stages must have unique IDs and depend only on earlier stages."
                )
            if (
                isinstance(stage.action, RenderAction)
                and stage.action.short_stage is not None
            ):
                if (
                    stage.action.short_stage not in shorts
                    or stage.action.short_stage not in stage.depends_on
                ):
                    raise ValueError(
                        "A child render must depend on the earlier stage that generates that short."
                    )
            if isinstance(stage.action, ShortsAction):
                shorts.add(stage.id)
            earlier.add(stage.id)
        return self


class Validation(SchemaV1):
    valid: bool
    revision: Timestamp
    expected_revision: Timestamp
    stage_count: int
    edit_count: int
    duration_us: Timestamp
    findings: tuple[Finding, ...]
    approvals: tuple[UUID, ...]
    compatibility: Compatibility | None = None


class PreparationError(InvalidEdit):
    pass


def validate_brief(project, brief):
    assets = {asset.id: asset for asset in project.assets}
    requested = {*brief.sources, *brief.references}
    if brief.brand and brief.brand.logo_asset_id:
        if (
            brief.brand.logo_asset_id not in brief.sources
            or assets.get(brief.brand.logo_asset_id) is None
            or assets[brief.brand.logo_asset_id].kind != "image"
        ):
            raise InvalidEdit("Assign the project-owned logo image as a source asset.")
    if requested - assets.keys():
        raise InvalidEdit("The brief references an asset outside this project.")
    if set(brief.references) & {asset for asset, _, _ in _asset_use(project.timeline)}:
        raise InvalidEdit(
            "A reference video is already in the timeline. Remove it before assigning the reference role."
        )
    if any(assets[identifier].kind != "video" for identifier in brief.references):
        raise InvalidEdit("Reference assets must be imported videos.")
    for item in (*brief.required, *brief.excluded):
        duration = assets[item.asset_id].duration_us
        if not duration or item.end_us > duration:
            raise InvalidEdit(
                "A required or excluded moment is outside the source duration."
            )


def output_settings(project: Project, requested: Format) -> ProjectSettings:
    if project.timeline.canvas:
        from reelio_core.canvas import canvas_size

        return ProjectSettings(
            resolution=canvas_size(project), frame_rate=requested.frame_rate
        )
    base = requested.resolution or output_resolution(
        project.settings.resolution, requested.aspect
    )
    if (
        project.timeline.output_aspect_ratio
        and project.timeline.output_aspect_ratio != requested.aspect
    ):
        raise InvalidEdit(
            "Set the project output aspect to the requested format before rendering."
        )
    if not project.timeline.output_aspect_ratio:
        # The ordinary renderer leaves settings dimensions as supplied.
        return ProjectSettings(resolution=base, frame_rate=requested.frame_rate)
    if output_resolution(base, requested.aspect) != base:
        raise InvalidEdit(
            "The selected resolution does not fit the renderer's aspect grid."
        )
    return ProjectSettings(resolution=base, frame_rate=requested.frame_rate)


def _profile(project, profile):
    timeline = project.timeline
    primary = ordered_clips(timeline.tracks[0]) if timeline.tracks else ()
    assets = {asset.id: asset for asset in project.assets}
    picture = tuple(clip for clip in primary if assets[clip.asset_id].kind == "video")
    mix = timeline.audio or AudioMix()
    if profile.audio != (AudioMix().source_enhancement):
        mix = mix.model_copy(update={"source_enhancement": profile.audio})
    if profile.duck_music:
        music = next((track for track in mix.tracks if track.role == "music"), None)
        if music:
            dialogue = next(
                (
                    track
                    for track in mix.tracks
                    if track.role in {"voiceover", "dialogue"}
                ),
                None,
            )
            mix = mix.model_copy(
                update={
                    "ducking": Ducking(
                        music_track_id=music.id,
                        dialogue_track_id=dialogue.id if dialogue else None,
                    )
                }
            )
    visual = timeline.visual or VisualSettings()
    if profile.saturation or profile.contrast:
        global_grade = Grade(
            controls=ColorControls(
                saturation=profile.saturation, contrast=profile.contrast
            )
        )
        visual = visual.model_copy(
            update={
                "grades": (
                    global_grade,
                    *(grade for grade in visual.grades if grade.clip_id is not None),
                )
            }
        )
    if profile.background == "blur":
        targets = {mask.clip_id for mask in visual.masks}
        filtered = {
            effect.clip_id
            for effect in visual.effects
            if effect.kind == "background-blur"
        }
        visual = visual.model_copy(
            update={
                "masks": (
                    *visual.masks,
                    *(
                        VisualMask(clip_id=clip.id, kind="ellipse")
                        for clip in picture
                        if clip.id not in targets
                    ),
                ),
                "effects": (
                    *visual.effects,
                    *(
                        VisualEffect(
                            clip_id=clip.id,
                            kind="background-blur",
                            start_us=clip.source_start_us,
                            end_us=clip.source_end_us,
                            intensity=0.25,
                        )
                        for clip in picture
                        if clip.id not in filtered
                    ),
                ),
            }
        )
    camera = list(timeline.camera)
    zoom = profile.camera
    if profile.zoom_per_minute is not None:
        zoom = max(zoom, min(0.55, profile.zoom_per_minute / 24))
    if zoom >= 0.04:
        existing = {effect.clip_id for effect in camera}
        for clip in picture:
            if clip.id not in existing:
                camera.append(
                    CameraEffect(
                        clip_id=clip.id,
                        start_us=clip.source_start_us,
                        end_us=clip.source_end_us,
                        keyframes=(
                            CameraKeyframe(
                                offset_us=clip.source_end_us - clip.source_start_us,
                                zoom=1 + min(0.20, zoom * 0.2),
                            ),
                        ),
                        framing="fit",
                    )
                )
    text = (
        tuple(
            item.model_copy(
                update={
                    "style": profile.captions
                    if item.words or profile.captions.effect == "none"
                    else profile.captions.model_copy(update={"effect": "none"})
                }
            )
            for item in timeline.text
        )
        if profile.captions
        else timeline.text
    )
    motion = (
        tuple(
            item.model_copy(
                update={
                    "animations": tuple(
                        animation.model_copy(
                            update={
                                "amount": round(animation.amount * profile.motion, 4)
                            }
                        )
                        for animation in item.animations
                    )
                }
            )
            for item in timeline.motion
        )
        if profile.motion
        else timeline.motion
    )
    if profile.palette and timeline.brand is None:
        from reelio_core.scene_models import Brand

        brand = Brand(accent=profile.palette[0])
    else:
        brand = timeline.brand
    scenes = list(timeline.scenes)
    composition = project.model_copy(
        update={"timeline": timeline.model_copy(update={"brand": brand})}
    )
    if profile.opening and not (scenes and scenes[0].start_us < 900_000):
        scenes.insert(
            0,
            make_scene(
                composition,
                profile.opening,
                TemplateOptions(
                    title=project.name, duration_us=900_000, intensity=profile.motion
                ),
                0,
            ),
        )
    if profile.closing:
        scenes.append(
            make_scene(
                composition,
                profile.closing,
                TemplateOptions(
                    title="Thank you", duration_us=1_000_000, intensity=profile.motion
                ),
                timeline_end(timeline),
            )
        )
    result = Timeline.model_validate(
        {
            **dict(timeline),
            "audio": mix if mix != AudioMix() else timeline.audio,
            "visual": visual if visual != VisualSettings() else timeline.visual,
            "camera": tuple(camera),
            "text": text,
            "brand": brand,
            "scenes": tuple(scenes),
            "motion": motion,
        }
    )
    if profile.transitions == "crossfade" and not result.transitions:
        for left, right in list(zip(picture, picture[1:]))[:20]:
            if (
                clip_end(left) == right.timeline_start_us
                and min(
                    left.source_end_us - left.source_start_us,
                    right.source_end_us - right.source_start_us,
                )
                >= 400_000
            ):
                result = add_transition(
                    project.model_copy(update={"timeline": result}),
                    Transition(
                        from_clip_id=left.id,
                        to_clip_id=right.id,
                        duration_us=200_000,
                    ),
                )
    return result


def _brief_treatment(project, brief):
    timeline = project.timeline
    video = {asset.id for asset in project.assets if asset.kind == "video"}
    picture = [
        clip
        for track in timeline.tracks
        for clip in track.clips
        if clip.asset_id in video
    ]
    camera = timeline.camera
    if brief.camera != "fit":
        existing = {item.clip_id: item for item in camera}
        for clip in picture:
            if clip.id in existing:
                continue
            points = ()
            if brief.camera == "stable-push":
                points = (
                    CameraKeyframe(
                        offset_us=clip.source_end_us - clip.source_start_us,
                        zoom=1 + 0.18 * brief.intensity,
                    ),
                )
            existing[clip.id] = CameraEffect(
                clip_id=clip.id,
                start_us=clip.source_start_us,
                end_us=clip.source_end_us,
                keyframes=points,
                framing="fit" if brief.camera == "fit" else "center",
            )
        camera = tuple(existing.values())
    mix = timeline.audio
    if brief.audio != Enhancement():
        mix = (mix or AudioMix()).model_copy(
            update={"source_enhancement": brief.audio, "source_cut_fade_us": 7000}
        )
    visual = timeline.visual
    if brief.visuals != "off":
        visual = visual or VisualSettings()
        visual = visual.model_copy(
            update={
                "grades": (
                    Grade(controls=color_preset(brief.visuals, brief.intensity)),
                    *(item for item in visual.grades if item.clip_id is not None),
                )
            }
        )
    text = timeline.text
    if brief.captions:
        text = tuple(
            item.model_copy(
                update={
                    "style": brief.captions
                    if item.words or brief.captions.effect == "none"
                    else brief.captions.model_copy(update={"effect": "none"})
                }
            )
            for item in text
        )
    motion = timeline.motion
    span = min(1_800_000, timeline_end(timeline))
    if brief.motion and span > 0 and not motion:
        motion = (
            make_preset(
                "minimal_lower_third",
                0,
                span,
                properties=MotionProperties(text=brief.objective[:75], font_size=38),
                transform=Transform(x=10, y=20, width=80, height=16, anchor_x=0),
                animation_duration_us=min(span, int(120_000 + 500_000 * brief.motion)),
            ),
        )
    return Timeline.model_validate(
        {
            **dict(timeline),
            "output_aspect_ratio": brief.format.aspect,
            "camera": camera,
            "audio": mix,
            "visual": visual,
            "brand": brief.brand or timeline.brand,
            "text": text,
            "motion": motion,
        }
    )


def _refine(project, edit):
    timeline = project.timeline
    updates = {}
    if edit.caption_size is not None:
        if not timeline.text:
            raise InvalidEdit("This project does not have timeline captions to resize.")
        updates["text"] = tuple(
            item.model_copy(
                update={
                    "style": item.style.model_copy(
                        update={"font_size": edit.caption_size}
                    )
                }
            )
            for item in timeline.text
        )
    if edit.zoom_intensity is not None:
        if not timeline.camera:
            raise InvalidEdit("This project has no camera effects to refine.")

        def zoom(point):
            return point.model_copy(
                update={"zoom": 1 + (point.zoom - 1) * edit.zoom_intensity}
            )

        updates["camera"] = tuple(
            item.model_copy(
                update={
                    "transform": zoom(item.transform),
                    "keyframes": tuple(zoom(key) for key in item.keyframes),
                }
            )
            for item in timeline.camera
        )
    if edit.music_gain_db is not None:
        if not timeline.audio or not any(
            track.role == "music" for track in timeline.audio.tracks
        ):
            raise InvalidEdit("Choose a short with an existing music track.")
        updates["audio"] = timeline.audio.model_copy(
            update={
                "tracks": tuple(
                    track.model_copy(update={"gain_db": edit.music_gain_db})
                    if track.role == "music"
                    else track
                    for track in timeline.audio.tracks
                )
            }
        )
    if not updates:
        raise InvalidEdit("Select at least one concrete refinement.")
    return Timeline.model_validate({**dict(timeline), **updates})


def apply_operation(project, operation, brief, store, transcripts):
    match operation:
        case Cut():
            return apply_cut(project, operation.edit)
        case Audio():
            return apply_audio(project, operation.edit)
        case Camera():
            if operation.edit.operation in {
                "track_subject",
                "reframe",
                "audio_sync",
            } or (isinstance(operation.edit, CameraPreset) and operation.edit.tracking):
                raise InvalidEdit(
                    "Run tracking or beat analysis explicitly and use the saved camera trajectory in the plan."
                )
            edited = edit_camera(project, operation.edit)
            if operation.edit.operation == "canvas":
                from reelio_clipping.analysis import track_canvas

                return track_canvas(project, edited, store)
            return edited
        case Visual():
            if isinstance(operation.edit, AutoGrade):
                raise InvalidEdit(
                    "Use a measured grade or preset in a plan. Run colour analysis separately."
                )
            return edit_visual(project, operation.edit, store)
        case Scene():
            return edit_scenes(project, operation.edit)
        case Text():
            if operation.operation == "delete":
                return delete_text(project, operation.target_id)
            if operation.operation == "add":
                return add_text(project, operation.element)
            return edit_text(
                project,
                operation.element.id,
                operation.element.model_dump(exclude={"id"}),
            )
        case Captions():
            source = transcripts.load(store, project.id, operation.transcript_id)
            if source.asset_id != operation.asset_id:
                raise InvalidEdit(
                    "Captions must use the transcript for the selected source."
                )
            cues = source.segments
            if operation.density in {"sparse", "dense"}:
                words_per_cue = 12 if operation.density == "sparse" else 5
                grouped = []
                for cue in cues:
                    if len(cue.words) <= words_per_cue:
                        grouped.append(cue)
                        continue
                    for index in range(0, len(cue.words), words_per_cue):
                        words = cue.words[index : index + words_per_cue]
                        grouped.append(
                            TimedText(
                                text=" ".join(word.text for word in words),
                                words=words,
                                start_us=words[0].start_us,
                                end_us=max(word.end_us for word in words),
                            )
                        )
                cues = tuple(grouped)
            return generate_captions(
                project, operation.asset_id, cues, operation.style, operation.replace
            )
        case Motion():
            if operation.operation == "add":
                return add_motion(project, operation.element)
            if operation.operation == "delete":
                return delete_motion(project, operation.target_id)
            return edit_motion(
                project,
                operation.target_id,
                operation.patch.model_dump(
                    exclude_none=True, exclude={"schema_version"}
                ),
            )
        case Style():
            return _profile(project, operation.profile)
        case StoryboardAction():
            return edit_scenes(
                project,
                (
                    SetBoard(operation="storyboard", storyboard=operation.storyboard),
                    BuildBoard(
                        operation="build_storyboard", replace=operation.replace_scenes
                    ),
                ),
            )
        case Refinement():
            return _refine(project, operation)
        case BriefTreatment():
            return _brief_treatment(project, brief)
    raise InvalidEdit("The operation is not supported by Director.")


def _asset_use(timeline):
    found = Counter()
    for track in timeline.tracks:
        for clip in track.clips:
            found[(clip.asset_id, clip.source_start_us, clip.source_end_us)] += 1
    if timeline.audio:
        for track in timeline.audio.tracks:
            for clip in track.clips:
                if clip.asset_id:
                    found[
                        (clip.asset_id, clip.source_start_us, clip.source_end_us)
                    ] += 1
    if timeline.background and timeline.background.asset_id:
        found[(timeline.background.asset_id, 0, 0)] += 1
    layout = timeline.production.layout if timeline.production else None
    if layout:
        if layout.facecam_id:
            found[(layout.facecam_id, 0, 0)] += 1
        if layout.showcase:
            for asset in (layout.showcase.artwork_id, layout.showcase.avatar_id):
                if asset:
                    found[(asset, 0, 0)] += 1
    for scene in timeline.scenes:
        for layer in scene.layers:
            if layer.asset_id:
                duration = (
                    layer.end_us or scene.content_duration_us or scene.duration_us
                ) - layer.start_us
                end = min(
                    layer.source_end_us or layer.source_start_us + duration,
                    layer.source_start_us + duration,
                )
                found[(layer.asset_id, layer.source_start_us, end)] += 1
            if layer.motion and layer.motion.properties.image_asset_id:
                found[(layer.motion.properties.image_asset_id, 0, 0)] += 1
        if scene.brand and scene.brand.logo_asset_id:
            found[(scene.brand.logo_asset_id, 0, 0)] += 1
    for motion in timeline.motion:
        if motion.properties.image_asset_id:
            found[(motion.properties.image_asset_id, 0, 0)] += 1
    if timeline.brand and timeline.brand.logo_asset_id:
        found[(timeline.brand.logo_asset_id, 0, 0)] += 1
    if timeline.visual:
        for mask in timeline.visual.masks:
            if mask.background_asset_id:
                found[(mask.background_asset_id, 0, 0)] += 1
    return found


def timeline_asset_ids(timeline):
    """Media inputs for a timeline, including unexpanded storyboard options."""
    used = {asset for asset, _, _ in _asset_use(timeline)}
    if timeline.storyboard:
        for shot in timeline.storyboard.scenes:
            used.update(shot.options.assets)
            if shot.audio_asset_id:
                used.add(shot.audio_asset_id)
            if shot.options.brand and shot.options.brand.logo_asset_id:
                used.add(shot.options.brand.logo_asset_id)
    return used


def enforce_moments(timeline, brief):
    use = _asset_use(timeline)
    for item in brief.excluded:
        if any(
            asset == item.asset_id and start < item.end_us and end > item.start_us
            for asset, start, end in use
        ):
            raise InvalidEdit(
                "An excluded source moment is still present in the proposed timeline."
            )
    for item in brief.required:
        covered = item.start_us
        for start, end in sorted(
            (a, b) for asset, a, b in use if asset == item.asset_id
        ):
            if start <= covered:
                covered = max(end, covered)
            if covered >= item.end_us:
                break
        if covered < item.end_us:
            raise InvalidEdit(
                "A required source moment is missing from the proposed timeline."
            )


def simulate_edit(project, action, brief, store, transcripts):
    authorized = set(brief.sources) | {
        asset for asset, _, _ in _asset_use(project.timeline)
    }
    current = project
    for index, operation in enumerate(action.operations, 1):
        try:
            timeline = apply_operation(current, operation, brief, store, transcripts)
            current = Project.model_validate({**dict(current), "timeline": timeline})
            if any(asset not in authorized for asset, _, _ in _asset_use(timeline)):
                raise InvalidEdit(
                    "Add the imported asset to the brief's sources before placing it in the edit."
                )
            validate_no_overlaps(timeline)
            if (
                current.timeline.visual
                and any(mask.kind == "person" for mask in current.timeline.visual.masks)
                and not model_available()
            ):
                raise InvalidEdit(
                    "The optional person segmentation model is unavailable."
                )
        except (ProjectError, ValidationError, ValueError, KeyError) as error:
            message = (
                error.errors()[0]["msg"]
                if isinstance(error, ValidationError)
                else str(error)
            )
            raise PreparationError(
                f"Operation {index} ({operation.kind}): {message}"
            ) from error
    return current


def timeline_findings(project, brief):
    findings = []
    timeline = project.timeline
    captions = resolve_text(timeline)
    duration = timeline_end(timeline)
    outside = sum(
        not (6 <= item.style.x <= 94 and 6 <= item.style.y <= 90) for item in captions
    )
    if outside:
        findings.append(
            Finding(
                level="warning",
                check="caption_safe_area",
                message=f"{outside} resolved captions have anchors outside the 6–94% horizontal or 6–90% vertical guide.",
            )
        )
    if any(item.end_us > duration or item.start_us < 0 for item in captions):
        findings.append(
            Finding(
                level="error",
                check="caption_timing",
                message="A caption extends beyond the available timeline.",
            )
        )
    if captions:
        findings.append(
            Finding(
                level="info",
                check="caption_timing",
                message=f"Checked {len(captions)} resolved caption intervals.",
            )
        )
    intervals = [
        (clip.timeline_start_us, clip_end(clip))
        for track in timeline.tracks
        for clip in track.clips
    ]
    intervals.extend(
        (scene.start_us, scene.end_us)
        for scene in timeline.scenes
        if not scene.background.transparent
    )
    end = 0
    gaps = 0
    for start, stop in sorted(intervals):
        gaps += max(0, start - end)
        end = max(end, stop)
    gaps += max(0, duration - end)
    if gaps:
        findings.append(
            Finding(
                level="warning",
                check="picture_gaps",
                message=f"The timeline has {gaps / 1e6:.3f} s without an opaque picture source.",
            )
        )
    if abs(duration - brief.duration_us) > max(1_000_000, brief.duration_us // 10):
        findings.append(
            Finding(
                level="info",
                check="duration_target",
                message=f"The edited timeline is {duration / 1e6:.2f} s; the brief target is {brief.duration_us / 1e6:.2f} s.",
            )
        )
    if brief.constraints:
        findings.append(
            Finding(
                level="info",
                check="editorial_constraints",
                message="Review the brief's free-text constraints. Validation checks typed source ranges and technical settings.",
            )
        )
    return tuple(findings)


def preflight(project, revision, plan, store, transcripts):
    findings = []
    current = project
    planned_edit = False
    profiles = []
    if plan.project_id != project.id:
        findings.append(
            Finding(
                level="error",
                check="project",
                message="This plan belongs to another project.",
            )
        )
    if revision != plan.target_revision:
        findings.append(
            Finding(
                level="error",
                check="revision",
                message=f"Timeline revision {revision} differs from plan base {plan.target_revision}. Rebase by reviewing the current edit.",
            )
        )
    if not findings:
        try:
            validate_brief(project, plan.brief)
            for stage in plan.stages:
                action = stage.action
                try:
                    if isinstance(action, EditAction):
                        current = simulate_edit(
                            current, action, plan.brief, store, transcripts
                        )
                        planned_edit = True
                        profiles.extend(
                            edit.profile
                            for edit in action.operations
                            if isinstance(edit, Style)
                        )
                    elif isinstance(action, ShortsAction):
                        if not set(action.analysis.asset_ids) <= set(
                            plan.brief.sources
                        ):
                            raise InvalidEdit(
                                "Select only authorized source assets for the shorts workflow."
                            )
                        from reelio_clipping.analysis import assets_for

                        assets_for(store, project.id, action.analysis)
                        findings.append(
                            Finding(
                                level="info",
                                check="shorts",
                                message="Short boundaries and candidate availability are validated again after analysis.",
                            )
                        )
                    elif action.short_stage is None:
                        enforce_moments(current.timeline, plan.brief)
                        settings = output_settings(current, plan.brief.format)
                        build_plan(current.model_copy(update={"settings": settings}))
                        for asset, _, _ in _asset_use(current.timeline):
                            store.media_path(project.id, asset)
                except (ProjectError, ValidationError, ValueError) as error:
                    raise PreparationError(f"{stage.title}: {error}") from error
            if planned_edit:
                enforce_moments(current.timeline, plan.brief)
                for asset, _, _ in _asset_use(current.timeline):
                    store.media_path(project.id, asset)
                if plan.validate_render and not any(
                    isinstance(i.action, RenderAction) for i in plan.stages
                ):
                    settings = output_settings(current, plan.brief.format)
                    build_plan(current.model_copy(update={"settings": settings}))
                findings.extend(timeline_findings(current, plan.brief))
        except (ProjectError, ValidationError, ValueError) as error:
            findings.append(
                Finding(level="error", check="plan", message=str(error)[:1200])
            )
    return Validation(
        valid=all(item.level != "error" for item in findings),
        revision=revision,
        expected_revision=plan.target_revision,
        stage_count=len(plan.stages),
        edit_count=sum(
            len(item.action.operations)
            for item in plan.stages
            if isinstance(item.action, EditAction)
        ),
        duration_us=timeline_end(current.timeline),
        findings=tuple(findings),
        approvals=tuple(item.id for item in plan.stages if item.approval),
        compatibility=compatibility(profiles[-1]) if profiles else None,
    )


class Recipe(SchemaV1):
    workflow: Workflow
    profile_id: UUID | None = None
    storyboard: Storyboard | None = None
    scene: SceneEdit | None = None
    transcript_id: UUID | None = None
    music_id: UUID | None = None
    title: ShortText = ""
    mode: Mode = "eco"
    preview: bool = True
    export: bool = False
    approvals: bool = True
    shorts_count: Annotated[int, Field(strict=True, ge=1, le=12)] = 3
    speech: Literal["local", "provided", "none"] = "local"
    refinements: Annotated[tuple[Refinement, ...], Field(max_length=8)] = ()
    compose: Annotated[tuple[Workflow, ...], Field(max_length=3)] = ()
    sound_effects: bool = False

    @model_validator(mode="after")
    def compatible(self):
        if self.scene and self.storyboard:
            raise ValueError("Supply a scene edit or a storyboard for one composition.")
        compatible = {
            "talking-head": {"reference-guided"},
            "reference-guided": {"talking-head"},
            "website-product-launch": {"reference-guided"},
            "branded-content": {"reference-guided"},
            "animated-explainer": {"reference-guided"},
            "prompt-to-scene": {"reference-guided"},
        }
        if len(set(self.compose)) != len(self.compose) or not set(
            self.compose
        ) <= compatible.get(self.workflow, set()):
            raise ValueError(
                "The selected skills compete to construct the edit. Keep one workflow and compose compatible treatments."
            )
        if (
            self.workflow == "reference-guided" or "reference-guided" in self.compose
        ) and not self.profile_id:
            raise ValueError(
                "Choose a saved style profile for Reference-Guided Editing."
            )
        if self.workflow == "podcast-shorts" and self.refinements:
            raise ValueError(
                "Apply shot-specific refinements to the generated short project."
            )
        if self.refinements and any(
            (
                self.scene,
                self.storyboard,
                self.transcript_id,
                self.music_id,
                self.sound_effects,
            )
        ):
            raise ValueError(
                "Keep a targeted refinement separate from scene, caption and audio construction."
            )
        return self


def _source_windows(asset, brief, available):
    excluded = sorted(
        (item.start_us, item.end_us)
        for item in brief.excluded
        if item.asset_id == asset.id
    )
    required = [
        (item.start_us, item.end_us)
        for item in brief.required
        if item.asset_id == asset.id
    ]
    cursor = 0
    windows = []
    for left, right in (*excluded, (asset.duration_us, asset.duration_us)):
        if left > cursor:
            needed = [(start, end) for start, end in required if cursor <= start < left]
            if needed:
                start = min(point for point, _ in needed)
                finish = max(point for _, point in needed)
                windows.append((start, min(left, max(finish, start + available))))
            elif not required and not windows:
                windows.append((cursor, min(left, cursor + available)))
        cursor = max(cursor, right)
    return windows


def recipe_plan(project, revision, brief, recipe, profile=None):
    validate_brief(project, brief)
    name = recipe.title or brief.objective[:65]
    stages = []
    base = uuid4()
    if recipe.refinements:
        edit = Stage(
            title="Apply structured feedback",
            approval=recipe.approvals,
            expected="One undoable edit of the current timeline.",
            action=EditAction(operations=recipe.refinements),
        )
        stages.append(edit)
        if recipe.preview:
            stages.append(
                Stage(
                    title="Render revised preview",
                    depends_on=(edit.id,),
                    action=RenderAction(kind="preview", mode=recipe.mode),
                )
            )
        if recipe.export:
            stages.append(
                Stage(
                    title="Export revised timeline",
                    depends_on=(stages[-1].id,),
                    approval=recipe.approvals,
                    action=RenderAction(kind="export", mode=recipe.mode),
                )
            )
        return Plan(
            id=base,
            project_id=project.id,
            target_revision=revision,
            brief=brief,
            workflow=recipe.workflow,
            profile_id=recipe.profile_id,
            stages=tuple(stages),
        )
    if recipe.workflow == "podcast-shorts":
        from reelio_core.camera import output_resolution as fitted_resolution

        aspect = "9:16"
        config = brief.format.model_copy(
            update={
                "aspect": aspect,
                "resolution": brief.format.resolution
                if brief.format.aspect == aspect
                else None,
            }
        )
        base_size = config.resolution or fitted_resolution(
            project.settings.resolution, aspect
        )
        width = max(144, min(2160, base_size.width // 18 * 18))
        if config.resolution and width != config.resolution.width:
            raise InvalidEdit(
                "The requested width is unavailable for Phase 10 vertical shorts. Choose a supported 9:16 resolution."
            )
        rate = config.frame_rate.numerator / config.frame_rate.denominator
        if not rate.is_integer() or not 12 <= rate <= 60:
            raise InvalidEdit(
                "Podcast shorts support integral frame rates from 12 to 60 fps."
            )
        eligible = {
            asset.id
            for asset in project.assets
            if asset.kind in {"video", "audio"} and asset.duration_us
        }
        sources = tuple(asset for asset in brief.sources if asset in eligible)
        if not sources:
            raise InvalidEdit("Select source recordings for Podcast Shorts Production.")
        brief = brief.model_copy(update={"format": config})
        style = None
        desired = max(3_000_000, min(180_000_000, brief.duration_us))
        if profile:
            desired = max(3_000_000, min(180_000_000, profile.average_shot_us * 6))
            style = ClippingStyle(
                name=profile.name,
                target_duration_us=desired,
                cut="pauses" if profile.cut_aggressiveness > 0.55 else "edges",
                camera_intensity=profile.camera,
                motion_intensity=profile.motion,
                normalize=profile.audio.normalize,
                denoise=profile.audio.denoise,
                opening=profile.opening is not None,
                closing=profile.closing is not None,
                transitions=profile.transitions == "crossfade",
                caption_y=min(88, max(55, profile.captions.y))
                if profile.captions
                else 79,
            )
        stage = Stage(
            id=uuid5(base, "shorts"),
            title="Analyze and create editable shorts",
            approval=recipe.approvals,
            expected="Ranked local candidates and editable portrait projects with shared sources.",
            action=ShortsAction(
                analysis=AnalysisRequest(
                    asset_ids=sources,
                    speech=recipe.speech,
                    content="podcast",
                    mode=recipe.mode,
                ),
                candidates=CandidateRequest(
                    revision=0, duration_us=desired, limit=recipe.shorts_count
                ),
                output=Output(width=width, fps=int(rate)),
                style=style,
                export_batch=recipe.export and not recipe.preview,
            ),
        )
        stages.append(stage)
        if recipe.preview:
            stages.append(
                Stage(
                    title="Render first short preview",
                    depends_on=(stage.id,),
                    action=RenderAction(
                        kind="preview", mode=recipe.mode, short_stage=stage.id
                    ),
                )
            )
            if recipe.export:
                stages.append(
                    Stage(
                        title="Export the first reviewed short",
                        depends_on=(stage.id, stages[-1].id),
                        approval=recipe.approvals,
                        action=RenderAction(
                            kind="export", mode=recipe.mode, short_stage=stage.id
                        ),
                    )
                )
    else:
        operations = []
        if recipe.workflow in {
            "website-product-launch",
            "branded-content",
            "animated-explainer",
            "prompt-to-scene",
        }:
            board = recipe.storyboard
            if brief.brand:
                operations.append(
                    Scene(edit=SetBrand(operation="brand", brand=brief.brand))
                )
            if recipe.scene:
                operations.append(Scene(edit=recipe.scene))
            elif board:
                if board.aspect_ratio != brief.format.aspect:
                    raise InvalidEdit("Use the brief’s aspect ratio in the storyboard.")
                operations.append(StoryboardAction(storyboard=board))
            else:
                from reelio_core.scene_models import BoardScene

                visual_assets = tuple(
                    item.id
                    for item in project.assets
                    if item.id in brief.sources and item.kind in {"image", "video"}
                )
                template = (
                    "browser-walkthrough"
                    if recipe.workflow == "website-product-launch"
                    else (
                        profile.layout
                        if profile and profile.layout
                        else "feature-highlight"
                    )
                )
                if template == "browser-walkthrough" and not visual_assets:
                    raise InvalidEdit(
                        "Select a previously approved local capture or imported screen for Website Product Launch."
                    )
                board = Storyboard(
                    objective=brief.objective,
                    target_duration_us=brief.duration_us,
                    aspect_ratio=brief.format.aspect,
                    scenes=(
                        BoardScene(
                            template=template,
                            options=TemplateOptions(
                                title=name,
                                assets=visual_assets[:1],
                                duration_us=brief.duration_us,
                                intensity=brief.intensity,
                            ),
                        ),
                    ),
                )
                operations.append(StoryboardAction(storyboard=board))
        else:
            tracks = project.timeline.tracks
            if not any(track.clips for track in tracks):
                sources = [
                    asset
                    for identifier in brief.sources
                    for asset in project.assets
                    if asset.id == identifier
                    and asset.kind == "video"
                    and asset.duration_us
                ]
                cursor = timeline_end(project.timeline)
                remaining = brief.duration_us
                capacities = []
                if profile and len(sources) > 1:
                    capacities = [
                        sum(
                            end - start
                            for start, end in _source_windows(
                                asset, brief, asset.duration_us
                            )
                        )
                        for asset in sources
                    ]
                later_capacity = sum(capacities)
                for index, asset in enumerate(sources):
                    window = remaining
                    if capacities:
                        later_capacity -= capacities[index]
                        share = ceil(remaining / (len(sources) - index))
                        needed_here = remaining - later_capacity
                        window = min(
                            remaining, max(profile.average_shot_us, share, needed_here)
                        )
                    for start, end in _source_windows(
                        asset, brief, max(500_000, window)
                    ):
                        if end - start < 100_000:
                            continue
                        operations.append(
                            Cut(
                                edit=AddClip(
                                    asset_id=asset.id,
                                    clip_id=uuid5(base, str(len(operations))),
                                    timeline_start_us=cursor,
                                    source_start_us=start,
                                    source_end_us=end,
                                )
                            )
                        )
                        cursor += end - start
                        remaining -= end - start
                    if remaining <= 0 and not brief.required:
                        break
                if not operations:
                    raise InvalidEdit(
                        "Select at least one suitable video source or place footage in the timeline."
                    )
            if recipe.transcript_id and brief.sources:
                operations.append(
                    Captions(
                        transcript_id=recipe.transcript_id,
                        asset_id=brief.sources[0],
                        density=profile.caption_density if profile else None,
                        style=brief.captions
                        or (profile.captions if profile else None)
                        or TextStyle(y=83),
                    )
                )
        operations.append(BriefTreatment())
        if recipe.music_id:
            music = next(
                (
                    asset
                    for asset in project.assets
                    if asset.id == recipe.music_id
                    and asset.has_audio
                    and asset.duration_us
                ),
                None,
            )
            if not music or music.id not in brief.sources:
                raise InvalidEdit(
                    "Select an authorized project source for background music."
                )
            operations.append(
                Audio(
                    edit=AddAudio(
                        operation="add_clip",
                        role="music",
                        asset_id=music.id,
                        gain_db=-24,
                        source_end_us=min(music.duration_us, brief.duration_us),
                    )
                )
            )
        if recipe.sound_effects:
            effects = (
                AddAudio(
                    operation="add_clip",
                    role="effects",
                    sound="whoosh",
                    source_end_us=min(brief.duration_us, 350_000),
                    gain_db=-20,
                )
                if recipe.workflow
                in {
                    "website-product-launch",
                    "branded-content",
                    "animated-explainer",
                    "prompt-to-scene",
                }
                else SoundDesign(operation="sound_design")
            )
            operations.append(Audio(edit=effects))
        if profile:
            operations.append(Style(profile=profile))
        edit = Stage(
            id=uuid5(base, "edits"),
            title="Apply creative brief",
            approval=recipe.approvals,
            expected="A single undoable group of inspectable timeline edits.",
            action=EditAction(operations=tuple(operations)),
        )
        stages.append(edit)
        if recipe.preview:
            stages.append(
                Stage(
                    title="Render and inspect preview",
                    depends_on=(edit.id,),
                    action=RenderAction(kind="preview", mode=recipe.mode),
                )
            )
        if recipe.export:
            stages.append(
                Stage(
                    title="Export the reviewed timeline",
                    depends_on=(stages[-1].id,),
                    approval=recipe.approvals,
                    action=RenderAction(kind="export", mode=recipe.mode),
                )
            )
    return Plan(
        id=base,
        project_id=project.id,
        target_revision=revision,
        brief=brief,
        workflow=recipe.workflow,
        profile_id=recipe.profile_id,
        stages=tuple(stages),
    )

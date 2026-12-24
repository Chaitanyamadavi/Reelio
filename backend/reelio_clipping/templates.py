"""Compile registered production looks against retained source clips."""

from typing import Literal
from uuid import UUID

from pydantic import Field

from reelio_core.camera_models import Canvas, OutputLayout, Showcase
from reelio_core.cut import SplitClip, apply_cut
from reelio_core.errors import InvalidEdit
from reelio_core.models import Name, TemplateState, Timeline
from reelio_core.recipe import EditRecipe
from reelio_core.schema import SchemaV1, Timestamp
from reelio_core.template_registry import TEMPLATES
from reelio_core.typography import caption_style
from reelio_core.visual_models import VideoBackground, VisualSettings
from reelio_render.ffmpeg import build_plan

from .advanced import animate, direct, rhythm_cuts, shot_boundaries
from .models import Candidate, Output, Produce, Style


class Template(SchemaV1):
    id: Name
    category: Name
    style: Style
    needs: Name
    composition: Literal["split", "showcase", "facecam"] | None = None
    background: VideoBackground | None = None


REGISTRY = {key: Template(id=key, **item) for key, item in TEMPLATES.items()}


class Look(SchemaV1):
    canvas: Canvas | None = None
    recipe: EditRecipe | None = None
    crop: bool = False
    template_id: Name | None = None
    width: Literal[720, 1080] | None = None
    background: VideoBackground | None = None
    clear_background: bool = False
    showcase: Showcase | None = None
    facecam_id: UUID | None = None
    hook: str = Field(default="", max_length=180)


class FullVideo(SchemaV1):
    asset_id: UUID
    plan: Produce


class Target(SchemaV1):
    project_id: UUID
    revision: Timestamp


class ApplyTemplates(SchemaV1):
    items: tuple[Target, ...] = Field(min_length=1, max_length=40)
    look: Look


class ApplyLook(SchemaV1):
    revision: Timestamp
    look: Look


def registered(key):
    if key not in REGISTRY:
        raise InvalidEdit("Choose a registered production template.")
    return REGISTRY[key]


def compile_plan(request, asset):
    if request.recipe and not request.template_id:
        request = request.model_copy(update={"template_id": "clean-captions"})
    if not request.template_id:
        return request
    definition = registered(request.template_id)
    if request.output.width not in (720, 1080):
        raise InvalidEdit("Choose 720 or 1080 for vertical delivery.")
    composition = definition.composition
    recipe = request.recipe.resolve() if request.recipe else None
    if recipe:
        if asset.kind != "video":
            raise InvalidEdit("Choose a video source for automated editing.")
        if request.beat_sync:
            raise InvalidEdit("Set beat_sync inside the editing recipe only.")
        if recipe.music_id and request.music_id and recipe.music_id != request.music_id:
            raise InvalidEdit("Choose one music asset for this recipe.")
        music = recipe.music_id or request.music_id
        recipe = recipe.model_copy(update={"music_id": music})
        overrides = {"music_id": music, "recipe": recipe}
        if recipe.background != "template":
            if composition:
                raise InvalidEdit("This template has a dedicated composition.")
            crop = recipe.background == "crop"
            overrides.update(
                crop=crop,
                background=None
                if crop
                else VideoBackground(
                    mode=recipe.background,
                    blur=55 if recipe.background == "blur" else 0,
                ),
            )
        request = request.model_copy(update=overrides)
    if composition == "facecam" and not request.facecam_id:
        raise InvalidEdit("Import a synchronized second video for this template.")
    if request.crop and (composition or request.background):
        raise InvalidEdit("Choose either a crop or a background composition.")
    if composition and request.background:
        raise InvalidEdit("This template has its own composition. Choose one layout.")
    if (
        request.showcase
        and composition != "showcase"
        or request.facecam_id
        and composition != "facecam"
    ):
        raise InvalidEdit(
            "The selected template does not use those composition assets."
        )
    bg = None if request.crop else request.background or definition.background
    if bg:
        bg = bg.model_copy(
            update={
                "width": request.output.width,
                **({"asset_id": asset.id} if bg.mode == "still" else {}),
            }
        )
    style = request.style or definition.style
    if recipe:
        camera = (
            style.camera
            if recipe.tracking == "template" or composition
            else recipe.tracking
        )
        style = style.model_copy(
            update={
                "camera": camera,
                "grade": recipe.grade or style.grade,
                "normalize": style.normalize
                if recipe.normalize is None
                else recipe.normalize,
                "transitions": False,
                "sound_effects": False,
            }
        )
    if composition == "facecam":
        style = style.model_copy(update={"cut": "off"})
    return request.model_copy(
        update={
            "crop": request.crop or (definition.id == "full-screen-crop" and not bg),
            "style": style,
            "background": bg,
            "split_screen": composition == "split",
            "showcase": request.showcase
            or (Showcase(channel="Reelio") if composition == "showcase" else None),
        }
    )


def stamp(timeline, plan, layout, signals=(), beats=(), dialogue=()):
    """Record generated IDs so later changes preserve unrelated manual layers."""
    ramps = beat_cuts = ()
    if plan.recipe:
        timeline, ramps, beat_cuts = direct(timeline, plan, signals, beats, dialogue)
    visual = timeline.visual or VisualSettings()
    generated = (
        *timeline.scenes,
        *timeline.motion,
        *timeline.transitions,
        *visual.effects,
        *timeline.audio.tracks,
    )
    recipe = plan.recipe
    if plan.crop:
        # Explicit fill layouts overwrite tracking targets with a fixed anchor.
        tracked = recipe and plan.style.camera in ("auto", "face", "action")
        layout = OutputLayout(framing="timeline" if tracked else "fill")
        if recipe:
            recipe = recipe.model_copy(update={"background": "crop"})
    state = TemplateState(
        key=plan.template_id,
        recipe=recipe,
        ramps=ramps,
        beat_cuts_us=beat_cuts,
        width=plan.output.width,
        layout=layout,
        opening_us=1_000_000 if plan.style.opening else 0,
        layers=tuple(x.id for x in generated),
        graded=tuple(g.clip_id for g in visual.grades if g.clip_id),
    )
    return timeline.model_copy(
        update={"production": state, "background": plan.background}
    )


def current_short(short, project, revision):
    t = project.timeline
    clips = [
        clip
        for track in t.tracks
        for clip in track.clips
        if clip.asset_id == short.asset_id
    ]
    state = t.production
    layouts = dict(short.layouts)
    updates = {
        "canvas": t.canvas,
        "name": project.name,
        "revision": revision,
        "background": t.background,
        "captioned": any(x.asset_id == short.asset_id for x in t.text),
    }
    if not state and short.recipe:
        updates.update(
            recipe=None,
            beat_cuts_us=(),
            speed_ramps=0,
            template="Source cut",
            template_id=None,
            layouts={},
        )
    if state:
        definition = REGISTRY.get(state.key)
        layouts.pop("vertical", None)
        if state.layout:
            layouts["vertical"] = state.layout
        updates.update(
            template_id=state.key,
            recipe=state.recipe,
            beat_cuts_us=state.beat_cuts_us,
            speed_ramps=len(state.ramps),
            template=state.recipe.origin.name
            if state.recipe and state.recipe.origin
            else definition.style.name
            if definition
            else state.key,
            output=short.output.model_copy(
                update={"width": t.background.width if t.background else state.width}
            ),
            layouts=layouts,
        )
    if clips:
        updates.update(
            footage_us=sum(c.source_end_us - c.source_start_us for c in clips),
            start_us=min(c.source_start_us for c in clips),
            end_us=max(c.source_end_us for c in clips),
            duration_us=max(
                [
                    c.timeline_start_us + c.source_end_us - c.source_start_us
                    for c in clips
                ]
                + [s.end_us for s in t.scenes]
            ),
        )
    if revision != short.revision:
        updates.update(review="pending", thumbnail_us=None, proposal_revision=None)
    return short.model_copy(update=updates)


def restyle(project, look, short=None, signals=(), beats=()):
    from .production import build_short, check_footage

    previous = project.timeline
    state = previous.production
    clips = previous.tracks[0].clips if previous.tracks else ()
    if not clips:
        raise InvalidEdit("Add video to the primary track before applying a template.")
    asset = next(a for a in project.assets if a.id == clips[0].asset_id)
    if asset.kind != "video":
        raise InvalidEdit("Choose a video timeline.")
    width = (
        look.width
        or (look.background.width if look.background else None)
        or (previous.background.width if previous.background else None)
        or (state.width if state else 1080)
    )
    if look.canvas and not (
        look.recipe
        or look.template_id
        or look.background
        or look.clear_background
        or look.crop
    ):
        from .production import smart_paths

        return smart_paths(
            previous.model_copy(update={"canvas": look.canvas}), signals, asset.id
        )
    if look.recipe and not look.template_id:
        layout = state.layout if state else None
        look = look.model_copy(
            update={
                "template_id": state.key if state else "clean-captions",
                "background": look.background or previous.background,
                "facecam_id": layout.facecam_id if layout else None,
                "showcase": layout.showcase if layout else None,
            }
        )
    if not look.template_id:
        if look.clear_background and look.background:
            raise InvalidEdit("Remove or replace the background in separate edits.")
        background = (
            None
            if look.clear_background or look.crop
            else look.background or previous.background
        )
        if background:
            background = background.model_copy(
                update={
                    "width": width,
                    **({"asset_id": asset.id} if background.mode == "still" else {}),
                }
            )
        if state:
            layout = state.layout
            caption_y = layout.caption_y if layout else None
            if look.crop:
                layout = OutputLayout(framing="fill", caption_y=caption_y)
            elif background or look.clear_background:
                layout = (
                    OutputLayout(caption_y=caption_y) if caption_y is not None else None
                )
            state = state.model_copy(update={"width": width, "layout": layout})
        elif not background:
            raise InvalidEdit("Choose a template first.")
        timeline = previous.model_copy(
            update={"background": background, "production": state}
        )
    else:
        plan = compile_plan(
            Produce(
                revision=0,
                template_id=look.template_id,
                recipe=look.recipe,
                background=look.background,
                crop=look.crop,
                output=Output(width=width),
                facecam_id=look.facecam_id,
                showcase=look.showcase,
                hook=look.hook,
                brand=previous.brand,
            ),
            asset,
        )
        style = plan.style
        layout = None
        if plan.showcase:
            if (
                plan.showcase.still_us >= asset.duration_us
                and not plan.showcase.artwork_id
            ):
                raise InvalidEdit("Choose a still within the source.")
            layout = OutputLayout(framing="fit", showcase=plan.showcase)
        elif plan.split_screen:
            layout = OutputLayout(framing="split")
        elif plan.facecam_id:
            face = next((a for a in project.assets if a.id == plan.facecam_id), None)
            if (
                len(clips) != 1
                or not face
                or face.id == asset.id
                or face.kind != "video"
                or (face.duration_us or 0) < asset.duration_us
            ):
                raise InvalidEdit(
                    "Facecam requires a continuous clip and a separate synchronized recording."
                )
            layout = OutputLayout(facecam_id=face.id)
        if plan.recipe and len(clips) == 1 and not plan.facecam_id:
            clip = clips[0]
            music = next((m for m in project.assets if m.id == plan.music_id), None)
            cuts = rhythm_cuts(
                clip.source_start_us,
                clip.source_end_us,
                1_000_000 if style.opening else 0,
                beats,
                signals,
                plan.recipe,
                music.duration_us if music else None,
            )
            if not cuts and (
                plan.recipe.transitions != "off" or plan.recipe.shot_interval_ms
            ):
                cuts = shot_boundaries(
                    clip.source_start_us, clip.source_end_us, signals, plan.recipe
                )
            for point in reversed(cuts):
                previous = apply_cut(
                    project.model_copy(update={"timeline": previous}),
                    SplitClip(
                        clip_id=clip.id,
                        timeline_time_us=clip.timeline_start_us
                        + point
                        - clip.source_start_us,
                    ),
                )
            clips = previous.tracks[0].clips
        candidate = Candidate(
            asset_id=asset.id,
            start_us=clips[0].source_start_us,
            end_us=clips[-1].source_end_us,
            score=0,
            components={},
            explanations=(),
            moment_us=short.moment_us if short else None,
        )
        # Reuse the production compiler with the original clip IDs and placements.
        generated = build_short(
            project,
            asset,
            candidate,
            (),
            (),
            signals,
            plan,
            style,
            False,
            ranges=[(c.source_start_us, c.source_end_us) for c in clips],
            retained=previous,
        )
        stamped = stamp(
            generated,
            plan,
            layout,
            signals,
            beats,
            [(t.asset_id, t.start_us, t.end_us) for t in previous.text],
        )
        generated = stamped
        owned = set(state.layers if state else ())

        def keep(items):
            return tuple(i for i in items if i.id not in owned)

        visual = previous.visual or VisualSettings()
        grade = generated.visual or VisualSettings()
        graded = set(state.graded if state else ()) | set(stamped.production.graded)
        combined = VisualSettings(
            grades=tuple(x for x in visual.grades if x.clip_id not in graded)
            + grade.grades,
            effects=keep(visual.effects) + grade.effects,
            masks=visual.masks,
            behind=visual.behind,
        )
        audio = generated.audio
        if previous.audio:
            audio = previous.audio.model_copy(
                update={
                    "tracks": keep(previous.audio.tracks) + audio.tracks,
                    "source_enhancement": audio.source_enhancement,
                    "source_cut_fade_us": audio.source_cut_fade_us,
                    "ducking": audio.ducking
                    or (
                        previous.audio.ducking
                        if previous.audio.ducking
                        and previous.audio.ducking.music_track_id not in owned
                        else None
                    ),
                }
            )

        def restyled(cue):
            if not cue.asset_id or not style.captions:
                return cue
            fmt = caption_style(style.captions, font_size=34).model_copy(
                update={"y": style.caption_y}
            )
            if style.name == "Anime Kinetic":
                fmt = fmt.model_copy(
                    update={
                        "animation": "pop",
                        "font_size": 44,
                        "outline": 4,
                        "shadow": 2,
                    }
                )
            if not cue.words:
                fmt = fmt.model_copy(update={"effect": "none"})
            return cue.model_copy(update={"style": animate(fmt, plan.recipe)})

        joins = keep(previous.transitions)
        edges = {(x.from_clip_id, x.to_clip_id) for x in joins}
        timeline = Timeline.model_validate(
            {
                **dict(stamped),
                "scenes": tuple(
                    sorted(
                        keep(previous.scenes) + generated.scenes,
                        key=lambda s: s.start_us,
                    )
                ),
                "motion": keep(previous.motion) + generated.motion,
                "transitions": joins
                + tuple(
                    x
                    for x in generated.transitions
                    if (x.from_clip_id, x.to_clip_id) not in edges
                ),
                "text": tuple(restyled(x) for x in previous.text),
                "visual": combined,
                "audio": audio,
            }
        )
    if look.canvas:
        from .production import smart_paths

        timeline = smart_paths(
            timeline.model_copy(update={"canvas": look.canvas}), signals, asset.id
        )
    candidate_project = type(project).model_validate(
        {**dict(project), "timeline": timeline}
    )
    plan = build_plan(candidate_project)
    if short and short.minimum_us:
        check_footage(plan)
    return timeline

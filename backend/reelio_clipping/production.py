import json
import os
from bisect import bisect_right
from textwrap import shorten
from uuid import UUID, uuid5

from pydantic import ValidationError

from reelio_core.audio_models import (
    AudioClip,
    AudioMix,
    AudioTrack,
    Ducking,
    Enhancement,
)
from reelio_core.camera import accent_motion
from reelio_core.camera_models import CameraEffect, CameraKeyframe, OutputLayout
from reelio_core.camera_models import Transform as CameraTransform
from reelio_core.cut import AddClip, apply_cut
from reelio_core.errors import (
    ExportNotFound,
    InvalidEdit,
    ProjectError,
)
from reelio_core.models import (
    FrameRate,
    Project,
    ProjectSettings,
    Resolution,
    TextElement,
    Timeline,
    WordAccent,
    word_spans,
)
from reelio_core.motion import make_preset
from reelio_core.motion_models import MotionProperties, Transform, Transition
from reelio_core.scene import make_scene
from reelio_core.scene_models import Brand, Layer, Scene, TemplateOptions
from reelio_core.store import media_fingerprint
from reelio_core.template_registry import TEMPLATES
from reelio_core.typography import caption_style, resolve_text
from reelio_core.visual import VISUAL_PRESETS, color_preset
from reelio_core.visual_models import (
    ElementDepth,
    Grade,
    SegmentationSettings,
    VisualEffect,
    VisualMask,
    VisualSettings,
)
from reelio_render.analysis import analyze
from reelio_render.ffmpeg import build_plan
from reelio_render.segmentation import model_available

from .advanced import animate, beat_grid, rhythm_cuts, shot_boundaries
from .analysis import FILLER, SIGNALS, camera_samples, structure
from .broll import place_broll
from .highlights import SHORTS_MINIMUM
from .models import Candidate, Produce, Production, ProductionItem, Short, Style
from .repository import Repository
from .templates import compile_plan, current_short, stamp

STYLES = {
    key: Style.model_validate(t["style"])
    for key, t in TEMPLATES.items()
    if t["category"] == "Editor"
}


def get_style(repo, identifier) -> Style:
    if isinstance(identifier, str):
        return STYLES[identifier]
    with repo.connect() as db:
        row = db.execute(
            "SELECT value FROM styles WHERE id=?", (str(identifier),)
        ).fetchone()
    if not row:
        raise ExportNotFound("Custom clipping style not found.")
    return Style.model_validate_json(row[0])


def _subtract(start, end, removals, minimum=400_000):
    # Merge overlapping proposed removals, and retain comprehensible pockets of speech.
    keep = []
    cursor = start
    for left, right in sorted(removals)[:90]:
        if right <= cursor or left >= end:
            continue
        if left - cursor >= minimum:
            keep.append((cursor, left))
        cursor = max(cursor, right)
    if end - cursor >= minimum:
        keep.append((cursor, end))
    return keep or [(start, end)]


def _paced_ranges(candidate, silence, cues, signals, brisk):
    """Remove quiet, still intervals only. Keep handles and a footage budget."""
    start, end = candidate.start_us, candidate.end_us
    floor = (
        candidate.window.min_seconds * 1_000_000 if candidate.window else SHORTS_MINIMUM
    )
    budget = end - start - floor
    if budget <= 0:
        return [(start, end)]
    protected = [(item.cue.start_us, item.cue.end_us) for item in cues]
    if candidate.moment_us is not None:
        protected.append(
            (candidate.moment_us - 1_000_000, candidate.moment_us + 1_000_000)
        )
    for signal in signals:
        if (
            signal.cuts
            or signal.voice
            or signal.visual >= 0.045
            or max(signal.expression, signal.reveal) >= 0.15
        ):
            protected.append((signal.start_us, signal.end_us))
    # For silent videos, a continuous run of still samples substitutes for audio silence.
    gaps = sorted(silence)
    if (
        not gaps
        and signals
        and not any(s.activity or s.audio or s.voice for s in signals)
    ):
        gaps = [(start, end)]
    pad = 160_000 if brisk else 320_000
    threshold = 900_000 if brisk else 1_600_000
    cuts = []
    protected.sort()
    for left, right in gaps:
        a, b = max(start, left), min(end, right)
        if b - a < threshold:
            continue
        cursor = a
        for x, y in protected + [(b, b)]:
            if x > b:
                x = b
            if x - cursor >= threshold:
                cuts.append(
                    (
                        cursor if cursor == start else cursor + pad,
                        x if x == end else x - pad,
                    )
                )
            cursor = max(cursor, y)
            if cursor >= b or x == b:
                break
    keep = []
    cursor = start
    for left, right in cuts[:24]:
        if budget <= 0:
            break
        if left > cursor and left - cursor < 400_000:
            continue
        size = min(budget, right - left)
        if 0 < end - left - size < 400_000:
            size = end - left - 400_000
        if size < 250_000:
            continue
        if left > cursor:
            keep.append((cursor, left))
        cursor = left + size
        budget -= size
    if cursor < end:
        keep.append((cursor, end))
    return keep


def cut_ranges(candidate, silence, cues, style, signals=()):
    start, end = candidate.start_us, candidate.end_us
    if style.cut in {"balanced", "brisk"}:
        return _paced_ranges(candidate, silence, cues, signals, style.cut == "brisk")
    if style.cut == "off":
        return [(start, end)]
    if style.cut == "shots":
        boundaries = [start, *shot_boundaries(start, end, signals), end]
        return list(zip(boundaries, boundaries[1:]))
    overlapping_cues = [(cue.cue.start_us, cue.cue.end_us) for cue in cues]
    for left, right in silence:
        if left <= start < right and right - start < 2_000_000:
            first = min((a for a, _ in overlapping_cues if a >= start), default=end)
            start = max(start, min(right - 110_000, first - 90_000))
        if left < end <= right and end - left < 2_000_000:
            last = max((b for _, b in overlapping_cues if b <= end), default=start)
            end = min(end, max(left + 130_000, last + 100_000))
    if end - start < 2_500_000:
        start, end = candidate.start_us, candidate.end_us
    removals = []
    if style.cut in {"pauses", "fillers"}:
        removals.extend(
            (max(start + 400_000, left + 140_000), min(end - 400_000, right - 145_000))
            for left, right in silence
            if right - left >= 850_000
            and left > start
            and right < end
            and not any(
                a < right - 145_000 and b > left + 140_000 for a, b in overlapping_cues
            )
        )
    if style.cut == "fillers":
        for item in cues:
            words = item.cue.words
            for index, word in enumerate(words[1:-1], 1):
                token = word.text.lower().strip(".,!?")
                if (
                    token in FILLER
                    and 110_000 <= word.end_us - word.start_us <= 550_000
                    and words[index - 1].end_us + 70_000 <= word.start_us
                    and word.end_us + 70_000 <= words[index + 1].start_us
                    and start + 500_000 < word.start_us < word.end_us < end - 500_000
                ):
                    removals.append((word.start_us - 20_000, word.end_us + 20_000))
    return _subtract(start, end, sorted(removals)[:24])


def align_shot_cuts(ranges, beats, opening):
    """Trim shot tails so their joins fall on nearby music onsets."""
    aligned = []
    position = opening
    matched = 0
    for start, end in ranges[:-1]:
        join = position + end - start
        index = bisect_right(beats, join)
        if index:
            adjustment = join - beats[index - 1]
            if adjustment <= 400_000 and end - start - adjustment >= 800_000:
                end -= adjustment
                matched += 1
        aligned.append((start, end))
        position += end - start
    return [*aligned, ranges[-1]], matched


def _caption_cues(cues, style, source_id, kinetic=False):
    for item in cues:
        cue = item.cue
        # Use bounded caption lines for vertical reading. Word timestamps remain source-relative.
        if not cue.words:
            # Imported untimed lines retain their supplied timestamps.
            yield TextElement(
                asset_id=source_id,
                text=cue.text,
                start_us=cue.start_us,
                end_us=cue.end_us,
                style=style
                if style.effect == "none"
                else style.model_copy(update={"effect": "none"}),
            )
            continue
        spans = word_spans(cue.text, cue.words)
        cursor = 0
        while cursor < len(cue.words):
            stop = cursor + 1
            while (
                stop < len(cue.words)
                and stop - cursor < (4 if kinetic else 8)
                and spans[stop][1] - spans[cursor][0] <= (21 if kinetic else 42)
                and cue.words[stop].end_us - cue.words[cursor].start_us <= 3_000_000
            ):
                stop += 1
            visible = cue.words[cursor:stop]
            yield TextElement(
                asset_id=source_id,
                text=cue.text[spans[cursor][0] : spans[stop - 1][1]],
                start_us=visible[0].start_us,
                end_us=max(word.end_us for word in visible),
                words=visible,
                style=style,
            )
            cursor = stop


def caption_short(project, dialogue, preset):
    timeline = project.timeline
    clips = timeline.tracks[0].clips if timeline.tracks else ()
    if not clips or any(
        c.asset_id != dialogue.asset_id
        or c.source_start_us < dialogue.start_us
        or c.source_end_us > dialogue.end_us
        for c in clips
    ):
        raise InvalidEdit("Transcribe the entire source range of this short.")
    if any(item.asset_id == dialogue.asset_id for item in timeline.text):
        raise InvalidEdit(
            "Edit existing captions in the timeline before adding another transcript."
        )
    from .templates import REGISTRY

    definition = REGISTRY.get(timeline.production.key) if timeline.production else None
    kinetic = bool(definition and definition.id == "anime-kinetic")
    style = caption_style(preset, font_size=34).model_copy(
        update={"y": definition.style.caption_y if definition else 79}
    )
    if kinetic:
        style = style.model_copy(
            update={"font_size": 44, "animation": "pop", "shadow": 2, "outline": 4}
        )
    style = animate(style, timeline.production.recipe if timeline.production else None)
    cues = structure(dialogue.asset_id, dialogue.segments)
    text = tuple(_caption_cues(cues, style, dialogue.asset_id, kinetic))
    if not text or not resolve_text(timeline.model_copy(update={"text": text})):
        raise InvalidEdit("No speech was detected in the retained footage.")
    updated = timeline.model_copy(update={"text": (*timeline.text, *text)})
    build_plan(project.model_copy(update={"timeline": updated}))
    return updated


def _camera(clip, style, signals):
    duration = clip.source_end_us - clip.source_start_us
    base = CameraTransform()
    tracked = []
    targets = []
    reset = False
    last_face = -2_000_000
    for item in signals:
        if not clip.source_start_us <= item.start_us < clip.source_end_us:
            continue
        reset |= bool(item.cuts)
        if item.cuts:
            last_face = -2_000_000
        if style.camera == "auto" and item.face_x is not None:
            last_face = item.start_us
        follow_face = style.camera == "face" or (
            style.camera == "auto" and item.start_us - last_face <= 1_000_000
        )
        x, y = (
            (item.face_x, item.face_y)
            if follow_face
            else (item.action_x, item.action_y)
        )
        if style.camera == "auto" and item.cuts and x is None:
            x, y = 0.5, 0.5
        if x is not None and y is not None:
            targets.append((item.start_us - clip.source_start_us, x, y, reset))
            reset = False
    framing = style.camera
    if framing in {"face", "action", "auto"}:
        framing = ("face" if framing == "face" else "subject") if targets else "center"
        if targets:
            # Leave space for paired keyframes around hard cuts across a long recording.
            if len(targets) > 48:
                targets = [
                    targets[round(i * (len(targets) - 1) / 47)] for i in range(48)
                ]
            _, x, y, _ = targets[0]
            base = CameraTransform(x=x, y=y)
            for offset, nx, ny, cut in targets[1:]:
                if len(tracked) >= 94:
                    break
                if cut:
                    # Hold through the previous shot. Never pan across a hard cut.
                    tracked.append(CameraKeyframe(offset_us=offset - 1, x=x, y=y))
                    x, y = nx, ny
                else:
                    x, y = 0.65 * x + 0.35 * nx, 0.65 * y + 0.35 * ny
                tracked.append(
                    CameraKeyframe(
                        offset_us=offset,
                        x=x,
                        y=y,
                        zoom=1 + style.camera_intensity * 0.12,
                    )
                )
    elif style.camera_intensity and duration >= 900_000:
        tracked = [
            CameraKeyframe(offset_us=duration // 3, zoom=1),
            CameraKeyframe(
                offset_us=duration // 3 * 2, zoom=1 + style.camera_intensity * 0.27
            ),
        ]
    return CameraEffect(
        clip_id=clip.id,
        start_us=clip.source_start_us,
        end_us=clip.source_end_us,
        framing=framing,
        transform=base,
        keyframes=tuple(tracked),
    )


def smart_paths(timeline, signals, asset_id):
    """Save a source-relative path separately from authored camera effects."""
    style = Style(name="Smart Crop", camera="auto", camera_intensity=0)
    tracks = []
    for track in timeline.tracks:
        clips = []
        for clip in track.clips:
            frame = clip.framing or (
                timeline.canvas.framing if timeline.canvas else None
            )
            if (
                frame
                and frame.mode == "smart"
                and clip.asset_id == asset_id
                and not clip.subject_path
            ):
                clip = clip.model_copy(
                    update={"subject_path": _camera(clip, style, signals)}
                )
            clips.append(clip)
        tracks.append(track.model_copy(update={"clips": tuple(clips)}))
    return timeline.model_copy(update={"tracks": tuple(tracks)})


def _picture_visual(clips, style, motion, enabled_person, recipe=None):
    grade, effects = (
        VISUAL_PRESETS[style.visual_preset] if style.visual_preset else (None, ())
    )
    if recipe and recipe.effect:
        effects = (*effects, recipe.effect)
    grade = style.grade or grade
    blur = style.background_blur or "background-blur" in effects
    depth = style.behind_subject or style.visual_preset == "behind-subject-typography"
    if depth and not enabled_person:
        raise InvalidEdit(
            "Provision the optional person model before enabling behind-subject typography."
        )
    if depth and not motion:
        raise InvalidEdit(
            "Add an opening hook and enable headline motion for behind-subject typography."
        )
    if not (grade or effects or blur or depth):
        return None
    types = tuple(dict.fromkeys((*effects, *(("background-blur",) if blur else ()))))
    return VisualSettings(
        grades=tuple(
            Grade(clip_id=clip.id, controls=color_preset(grade, 0.42)) for clip in clips
        )
        if grade
        else (),
        effects=tuple(
            VisualEffect(
                clip_id=clip.id,
                kind=kind,
                start_us=clip.source_start_us,
                end_us=clip.source_end_us,
                intensity=0.28,
                layer=index,
            )
            for clip in clips
            for index, kind in enumerate(types)
        ),
        masks=tuple(
            VisualMask(
                clip_id=clip.id,
                kind="person" if depth else "ellipse",
                segmentation=SegmentationSettings(fallback="original"),
            )
            for clip in clips
        )
        if (blur or depth)
        else (),
        behind=(ElementDepth(kind="motion", element_id=motion[0].id),) if depth else (),
    )


def _audio(asset, ranges, placements, project, request, style, content_end):
    tracks = []
    if asset.kind == "audio":
        tracks.append(
            AudioTrack(
                name="Recording",
                role="dialogue",
                clips=tuple(
                    AudioClip(
                        asset_id=asset.id,
                        timeline_start_us=time,
                        source_start_us=left,
                        source_end_us=right,
                        enhancement=Enhancement(
                            normalize=style.normalize, denoise=style.denoise
                        ),
                    )
                    for (left, right), time in zip(ranges, placements, strict=True)
                ),
            )
        )
    ducking = None
    if request.music_id:
        music = next(
            (item for item in project.assets if item.id == request.music_id), None
        )
        if music is None or not music.has_audio or not music.duration_us:
            raise InvalidEdit("Choose imported music with a known duration.")
        duration = min(music.duration_us, content_end)
        track = AudioTrack(
            name="Music",
            role="music",
            gain_db=-4 if style.cut == "shots" and not asset.has_audio else -24,
            clips=(
                AudioClip(
                    asset_id=music.id,
                    source_end_us=duration,
                    duration_us=content_end
                    if 50_000 <= duration < content_end
                    else None,
                    fade_in_us=min(250_000, duration // 4),
                    fade_out_us=min(350_000, duration // 4),
                ),
            ),
        )
        ducking = (
            Ducking(
                music_track_id=track.id,
                dialogue_track_id=tracks[0].id if tracks else None,
            )
            if asset.has_audio
            else None
        )
        tracks.append(track)
    if style.sound_effects:
        tracks.append(
            AudioTrack(
                name="Short accents",
                role="effects",
                gain_db=-16,
                clips=(AudioClip(sound="whoosh", source_end_us=350_000),),
            )
        )
    return AudioMix(
        tracks=tuple(tracks),
        ducking=ducking,
        source_enhancement=Enhancement(
            normalize=style.normalize, denoise=style.denoise
        ),
        source_cut_fade_us=9_000 if len(ranges) > 1 else 0,
    )


def check_footage(plan):
    """Exclude intro/outro scenes, silence padding and gaps from the floor."""
    video = [part for part in plan.segments if part.asset is not None]
    # Timeline refinements may split a source, or insert a replay. Only
    # count the union of source ranges for each asset toward the minimum.
    covered = {}
    unique = 0
    for part in sorted(video, key=lambda s: s.source_start_us):
        start = part.source_start_us
        end = start + part.source_duration_us
        cursor = covered.get(part.asset.id, 0)
        unique += max(0, end - max(cursor, start))
        covered[part.asset.id] = max(cursor, end)
    if unique < SHORTS_MINIMUM or sum(part.frames for part in video) < 15 * plan.rate:
        raise InvalidEdit(
            "Generate Shorts requires at least 15 seconds of video after trimming."
        )


def build_short(
    project: Project,
    asset,
    candidate,
    cues,
    silence,
    signals,
    request,
    style,
    enabled_person,
    ranges=None,
    broll=(),
    retained=None,
) -> Timeline:
    recommendation = candidate.recommendation
    hook = request.hook or (recommendation.hook if recommendation else "")
    brand = request.brand or Brand()
    opening = 1_000_000 if style.opening else 0
    closing = 1_250_000 if style.closing else 0
    if ranges is None:
        ranges = cut_ranges(candidate, silence, cues, style, signals)
    if not ranges:
        raise InvalidEdit("There is no usable source in the selected range.")
    sizes = project.settings.resolution
    timeline = project.timeline.model_copy(
        update={
            "output_aspect_ratio": "9:16",
            "brand": brand,
            "canvas": request.canvas or (retained.canvas if retained else None),
        }
    )
    clips = []
    placements = []
    position = opening
    if retained:
        delta = opening - (retained.production.opening_us if retained.production else 0)
        delta = max(delta, -min(c.timeline_start_us for c in retained.tracks[0].clips))
        clips = [
            c.model_copy(update={"timeline_start_us": c.timeline_start_us + delta})
            for c in retained.tracks[0].clips
        ]
        placements = [c.timeline_start_us for c in clips]
        position = max(
            c.timeline_start_us + c.source_end_us - c.source_start_us for c in clips
        )
        track = retained.tracks[0].model_copy(update={"clips": tuple(clips)})
        timeline = timeline.model_copy(update={"tracks": (track, *retained.tracks[1:])})
    for left, right in () if retained else ranges:
        edit = AddClip(
            asset_id=asset.id,
            source_start_us=left,
            source_end_us=right,
            timeline_start_us=position,
        )
        timeline = apply_cut(project.model_copy(update={"timeline": timeline}), edit)
        clip = timeline.tracks[0].clips[-1]
        clips.append(clip)
        placements.append(position)
        position += right - left
    source_end = position
    title = (
        request.title
        or (recommendation.title if recommendation else "")
        or (candidate.excerpt[:75].strip() or project.name)
    )
    subtitle = request.closing or "Thanks for watching"
    scenes = []
    if opening:
        scenes.append(
            make_scene(
                project,
                "hero-introduction",
                TemplateOptions(
                    title=hook or title,
                    duration_us=opening,
                    intensity=style.motion_intensity,
                ),
                0,
            )
        )
    if asset.kind == "audio" or request.image_id:
        artwork_title = shorten(title, width=72, placeholder="…")
        if artwork_title == "…":
            artwork_title = title[:71] + "…"
        artwork_size = (
            30 if len(artwork_title) > 43 else 40 if len(artwork_title) > 24 else 52
        )
        layers = [
            Layer(
                kind="text",
                name="Short title",
                text=artwork_title,
                font_size=artwork_size,
                transform=Transform(y=26, width=90, height=23),
            )
        ]
        if request.image_id:
            layers.append(
                Layer(
                    kind="image",
                    name="Supporting image",
                    asset_id=request.image_id,
                    transform=Transform(y=48, width=85, height=38),
                )
            )
        scenes.append(
            Scene(
                name="Recording artwork"
                if asset.kind == "audio"
                else "Supporting artwork",
                start_us=opening,
                duration_us=source_end - opening,
                width=sizes.width,
                height=sizes.height,
                layers=tuple(layers if asset.kind == "audio" else layers[1:]),
                **(
                    {}
                    if asset.kind == "audio"
                    else {"background": {"transparent": True}}
                ),
            )
        )
    else:
        scenes.extend(
            Scene(
                name=f"B-roll · {item.asset.filename[:90]}",
                start_us=item.start_us,
                duration_us=item.duration_us,
                width=sizes.width,
                height=sizes.height,
                layers=(item.layer(item.start_us),),
                background={"transparent": True},
            )
            for item in broll
        )
    if closing:
        scenes.append(
            make_scene(
                project,
                "call-to-action",
                TemplateOptions(
                    title=subtitle,
                    duration_us=closing,
                    intensity=style.motion_intensity,
                ),
                source_end,
            )
        )
    if request.keywords and style.captions:
        keywords = request.keywords
    else:
        keywords = ()
    text = ()
    if style.captions:
        caption = caption_style(
            style.captions, font_size=34, keywords=keywords, accent=brand.accent
        ).model_copy(
            update={
                "y": style.caption_y,
                "font_family": brand.font_family,
                "colour": brand.text,
            }
        )
        kinetic = style.name == "Anime Kinetic"
        if kinetic:
            caption = caption.model_copy(
                update={
                    "animation": "pop",
                    "duration_ms": 150,
                    "outline": 4,
                    "font_size": 44,
                    "shadow": 2,
                }
            )
        elif style.captions in ("minimal", "cinematic"):
            caption = caption.model_copy(update={"font_weight": "bold"})
        caption = animate(caption, request.recipe)
        text = tuple(_caption_cues(cues, caption, asset.id, kinetic))
        if kinetic and text:
            peak = candidate.moment_us or (candidate.start_us + candidate.end_us) // 2

            def emphasize(cue):
                tokens = [w.text for w in cue.words] or cue.text.split()
                if not tokens:
                    return cue
                index = max(
                    range(len(tokens)),
                    key=lambda i: (tokens[i].isupper(), len(tokens[i])),
                )
                if (
                    not tokens[index].isupper()
                    and not cue.start_us - 500000 <= peak <= cue.end_us + 500000
                ):
                    return cue
                return cue.model_copy(
                    update={
                        "style": caption.model_copy(
                            update={"accents": (WordAccent(index=index, glow=2),)}
                        )
                    }
                )

            text = tuple(emphasize(c) for c in text)
    if asset.kind == "audio":
        text = tuple(
            TextElement(
                text=item.text,
                start_us=item.start_us,
                end_us=item.end_us,
                words=item.words,
                style=item.style,
            )
            for item in resolve_text(timeline.model_copy(update={"text": text}))
            if item.end_us - item.start_us >= 20_000
        )
        timeline = timeline.model_copy(update={"tracks": ()})
    motion = ()
    if hook and style.motion_intensity and not opening:
        end = min(source_end, 1_800_000)
        motion = (
            make_preset(
                "cinematic_title",
                0,
                end,
                properties=MotionProperties(
                    text=hook[:180],
                    colour=brand.text,
                    accent=brand.accent,
                    font_family=brand.font_family,
                    font_size=52,
                ),
                transform=Transform(x=50, y=24, width=84, height=22),
                animation_duration_us=min(
                    end, round(150_000 + style.motion_intensity * 400_000)
                ),
            ),
        )
    picture = tuple(clips) if asset.kind == "video" else ()
    transitions = ()
    if style.transitions and len(picture) > 1:
        transitions = tuple(
            Transition(
                from_clip_id=left.id,
                to_clip_id=right.id,
                kind="crossfade",
                duration_us=180_000,
            )
            for left, right in list(zip(picture, picture[1:]))[:20]
            if min(
                left.source_end_us - left.source_start_us,
                right.source_end_us - right.source_start_us,
            )
            >= 400_000
        )
    camera = tuple(_camera(clip, style, signals) for clip in picture)
    if style.name == "Anime Kinetic" and len(camera) == 1:
        effect = camera[0]
        peak = candidate.moment_us or (effect.start_us + effect.end_us) // 2
        camera = (accent_motion(effect, peak - effect.start_us, 1.23, 120000),)
    return Timeline.model_validate(
        {
            **dict(timeline),
            "scenes": tuple(scenes),
            "text": text,
            "motion": motion,
            "transitions": transitions,
            "audio": _audio(
                asset, ranges, placements, project, request, style, source_end + closing
            ),
            "camera": camera,
            "visual": _picture_visual(
                picture, style, motion, enabled_person, request.recipe
            )
            if picture
            else None,
        }
    )


def _one(store, repo, job, candidate, project, asset, request, settings, checks):
    request = compile_plan(request, asset)
    recommendation = candidate.recommendation
    style = request.style or get_style(
        repo,
        recommendation.style
        if recommendation and recommendation.style and request.use_recommendation_style
        else request.style_id,
    )
    name = request.clip_name or (
        request.title
        or (recommendation.title if recommendation else "")
        or candidate.excerpt[:76].strip()
        or f"{asset.filename.rsplit('.', 1)[0]} at {candidate.start_us // 1_000_000}s"
    )
    name = name[:120].strip()
    request = request.model_copy(
        update={"brand": request.brand or project.timeline.brand}
    )
    identifier = uuid5(
        candidate.id,
        json.dumps(
            [
                candidate.model_dump(mode="json", exclude={"selected"}),
                request.model_dump(
                    mode="json",
                    exclude={"candidate_ids", "revision", "beat_sync", "broll_ids"},
                ),
                *([{"beat_sync": 1}] if request.beat_sync else []),
                *(
                    [{"broll_ids": [str(item) for item in request.broll_ids]}]
                    if request.broll_ids
                    else []
                ),
                style.model_dump(mode="json"),
                *([{"artwork_version": 2}] if asset.kind == "audio" else []),
            ],
            sort_keys=True,
        ),
    )
    asset_ids = {
        asset.id,
        request.music_id,
        request.image_id,
        (request.brand or project.timeline.brand or Brand()).logo_asset_id,
    } - {None}
    assets = {item.id: item for item in project.assets}
    if request.background and request.background.asset_id:
        asset_ids.add(request.background.asset_id)
    layouts = {}
    if (
        sum((bool(request.showcase), bool(request.facecam_id), request.split_screen))
        > 1
    ):
        raise InvalidEdit("Choose a single composition for this batch.")
    if request.showcase:
        show = request.showcase
        for key in (show.artwork_id, show.avatar_id):
            if key:
                if key not in assets or assets[key].kind != "image":
                    raise InvalidEdit("Choose an imported image for artwork or avatar.")
                asset_ids.add(key)
        if not show.artwork_id and show.still_us >= (asset.duration_us or 0):
            raise InvalidEdit("Choose a still inside the source video.")
        layouts = dict.fromkeys(
            ("vertical", "horizontal"), OutputLayout(framing="fit", showcase=show)
        )
    elif request.facecam_id:
        face = assets.get(request.facecam_id)
        if (
            not face
            or face.kind != "video"
            or face.id == asset.id
            or (face.duration_us or 0) < asset.duration_us
        ):
            raise InvalidEdit(
                "Choose a separate, synchronized facecam covering the full recording."
            )
        asset_ids.add(face.id)
        layouts = dict.fromkeys(
            ("vertical", "horizontal"),
            OutputLayout(framing="timeline", facecam_id=face.id),
        )
    elif request.split_screen:
        layouts = dict.fromkeys(
            ("vertical", "horizontal"), OutputLayout(framing="split")
        )
    if not asset_ids.issubset(assets):
        raise InvalidEdit("A selected support asset does not exist in this project.")
    if len(set(request.broll_ids)) != len(request.broll_ids):
        raise InvalidEdit("Choose each B-roll asset once.")
    if any(
        identifier not in assets
        or assets[identifier].kind not in {"image", "video"}
        or (assets[identifier].kind == "video" and not assets[identifier].duration_us)
        for identifier in request.broll_ids
    ):
        raise InvalidEdit(
            "Choose imported B-roll images or video with a known duration."
        )
    if request.image_id and assets[request.image_id].kind != "image":
        raise InvalidEdit("The supporting artwork must be an imported image.")
    with repo.connect() as db:
        cue_rows = db.execute(
            "SELECT cue FROM transcript WHERE job=? AND asset=? AND start<? AND end>? ORDER BY start LIMIT 800",
            (str(job), str(asset.id), candidate.end_us, candidate.start_us),
        ).fetchall()
        rows = db.execute(
            "SELECT signals,silence FROM chunk WHERE job=? AND asset=? AND start<? AND end>? ORDER BY start",
            (str(job), str(asset.id), candidate.end_us, candidate.start_us),
        ).fetchall()
    from .models import Segment

    cues = [Segment.model_validate_json(row[0]) for row in cue_rows]
    if job is None:
        from .models import TranscriptInput

        raw = repo.input(asset.id, "transcript")
        if raw:
            cues = list(
                structure(asset.id, TranscriptInput.model_validate_json(raw).cues)
            )
    silence = [item for row in rows for item in json.loads(row["silence"])]
    signals = [
        item
        for row in rows
        for item in SIGNALS.validate_json(row["signals"])
        if candidate.start_us <= item.start_us < candidate.end_us
    ]
    ranges = None
    if job is None:
        # A whole-video template can split at visual boundaries for transitions,
        # but must preserve every interval, including pauses and quiet footage.
        ranges = [(candidate.start_us, candidate.end_us)]
        smart = request.canvas and request.canvas.framing.mode == "smart"
        if smart or request.recipe or not request.background or style.transitions:
            signals = camera_samples(
                store,
                repo,
                asset,
                style.model_copy(update={"camera": "auto"}) if smart else style,
                os.environ.get("REELIO_FFMPEG", "ffmpeg"),
                joins=True,
                recipe=request.recipe,
            )
            if style.transitions:
                ranges = cut_ranges(
                    candidate,
                    (),
                    cues,
                    style.model_copy(update={"cut": "shots"}),
                    signals,
                )

    matched = None
    warning = None
    if request.beat_sync:
        matched = 0
        if style.cut != "shots" or asset.kind != "video" or asset.has_audio:
            warning = "Beat sync uses sampled shots from video without source audio."
        elif request.music_id is None:
            warning = "Choose background music to synchronize cuts."
        else:
            ranges = cut_ranges(candidate, silence, cues, style, signals)
            music = assets[request.music_id]
            if not music.has_audio or not music.duration_us:
                raise InvalidEdit("Choose imported music with a known duration.")
            if len(ranges) < 2:
                warning = "No sampled shot joins were available for beat sync."
            else:
                path = store.media_path(project.id, music.id)
                identity = media_fingerprint(path)
                result = analyze(
                    path,
                    (identity[3], identity[2]),
                    os.environ.get("REELIO_FFMPEG", "ffmpeg"),
                )
                checks = {**checks, music.id: identity}
                if len(result.beats_us) >= 4:
                    ranges, matched = align_shot_cuts(
                        ranges,
                        result.beats_us,
                        1_000_000 if style.opening else 0,
                    )
                if not matched:
                    warning = "No recurring beat was close enough to a shot join. Source pacing kept."
    generated = candidate.moment_us is not None
    if generated:
        if ranges is None:
            ranges = cut_ranges(candidate, silence, cues, style, signals)
        floor = (
            candidate.window.min_seconds * 1_000_000
            if candidate.window
            else SHORTS_MINIMUM
        )
        if sum(b - a for a, b in ranges) < floor:
            ranges = [(candidate.start_us, candidate.end_us)]
            if matched:
                matched = 0
            warning = "Kept the full source cut to preserve 15 seconds of footage."
    beats = beat_grid(store, project.id, asset, request.recipe, project.assets)
    if request.recipe and not request.facecam_id:
        if ranges is None:
            ranges = cut_ranges(candidate, silence, cues, style, signals)
        music = assets.get(request.music_id)
        position = 1_000_000 if style.opening else 0
        expanded = []
        matched = 0
        remaining = 12
        for left, right in ranges:
            cuts = rhythm_cuts(
                left,
                right,
                position,
                beats,
                signals,
                request.recipe,
                music.duration_us if music else None,
            )[:remaining]
            matched += len(cuts)
            if remaining and not cuts and request.recipe.shot_interval_ms:
                cuts = shot_boundaries(left, right, signals, request.recipe)[:remaining]
            remaining -= len(cuts)
            expanded.extend(zip([left, *cuts], [*cuts, right], strict=True))
            position += right - left
        ranges = expanded
        if (
            not matched
            and len(ranges) == 1
            and request.recipe.transitions != "off"
            and not request.recipe.shot_interval_ms
        ):
            left, right = ranges[0]
            cuts = shot_boundaries(left, right, signals, request.recipe)
            ranges = list(zip([left, *cuts], [*cuts, right], strict=True))
        if request.recipe.beat_sync and not matched:
            warning = "No recurring beat matched the available cut length. Kept source timing."
    broll = ()
    if request.broll_ids:
        if ranges is None:
            ranges = cut_ranges(candidate, silence, cues, style, signals)
        broll = place_broll(
            tuple(assets[item] for item in request.broll_ids if item != asset.id),
            cues,
            ranges,
            1_000_000 if style.opening else 0,
        )
        asset_ids.update(item.asset.id for item in broll)
        if not broll:
            message = "No selected B-roll matched a usable transcript cue."
            warning = f"{warning} {message}" if warning else message
    person = model_available()

    def build(child):
        timeline = build_short(
            child,
            asset,
            candidate,
            cues,
            silence,
            signals,
            request,
            style,
            person,
            ranges,
            broll,
        )
        if request.template_id:
            timeline = stamp(
                timeline,
                request,
                layouts.get("vertical"),
                signals,
                beats,
                [(c.asset_id, c.cue.start_us, c.cue.end_us) for c in cues],
            )
        elif request.background:
            timeline = timeline.model_copy(update={"background": request.background})
        if request.canvas:
            timeline = smart_paths(timeline, signals, asset.id)
        plan = build_plan(Project.model_validate({**dict(child), "timeline": timeline}))
        if generated:
            check_footage(plan)
        return timeline

    snapshot = store.create_short(
        project.id, identifier, name, settings, tuple(asset_ids), checks, build
    )
    duration = None
    if generated:
        plan = build_plan(snapshot.project)
        check_footage(plan)
        duration = round(plan.segments[-1].end_frame * 1_000_000 / plan.rate)
    tracks = snapshot.project.timeline.tracks
    footage = [
        clip for track in tracks for clip in track.clips if clip.asset_id == asset.id
    ]
    short = Short(
        canvas=snapshot.project.timeline.canvas,
        analysis_id=job if request.template_id else None,
        template_id=request.template_id,
        background=snapshot.project.timeline.background,
        asset_id=asset.id,
        captioned=bool(resolve_text(snapshot.project.timeline)),
        removed_us=max(0, candidate.end_us - candidate.start_us - duration)
        if duration
        else 0,
        template=style.name,
        moment_us=candidate.moment_us,
        layouts=layouts,
        footage_us=sum(c.source_end_us - c.source_start_us for c in footage),
        minimum_us=SHORTS_MINIMUM if generated else 0,
        duration_us=duration,
        start_us=min((clip.source_start_us for clip in footage), default=None),
        end_us=max((clip.source_end_us for clip in footage), default=None),
        project_id=identifier,
        candidate_id=candidate.id,
        name=snapshot.project.name,
        revision=snapshot.revision,
        title=request.title or (recommendation.title if recommendation else ""),
        description=recommendation.description if recommendation else "",
        output=request.output,
    )
    if request.template_id:
        short = current_short(short, snapshot.project, snapshot.revision)
    return short, matched, warning, len(broll) if request.broll_ids else None


def produce(store, repo: Repository, job: UUID, request: Produce) -> Production:
    project = store.load(repo.project_id)
    assets = {item.id: item for item in project.assets}
    with repo.connect() as db:
        page = repo.check_revision(job, request.revision, db)
        raw = repo.analysis(job, db)["fingerprints"]
    indexes = {item.id: item for item in page.items}
    wanted = request.candidate_ids or tuple(
        item.id for item in page.items if item.selected
    )
    if not wanted or len(wanted) > 40 or set(wanted) - set(indexes):
        raise InvalidEdit("Select up to 40 existing clip candidates.")
    if len(set(wanted)) != len(wanted):
        raise InvalidEdit("Select each candidate once.")
    settings = ProjectSettings(
        resolution=Resolution(width=request.output.width, height=request.output.height),
        frame_rate=FrameRate(numerator=request.output.fps, denominator=1),
    )
    checks = {UUID(key): tuple(value) for key, value in json.loads(raw).items()}
    results = []
    for identifier in wanted:
        candidate = indexes[identifier]
        asset = assets.get(candidate.asset_id)
        try:
            if asset is None:
                raise InvalidEdit("Source media is missing.")
            short, matched, warning, broll_count = _one(
                store, repo, job, candidate, project, asset, request, settings, checks
            )
            with repo.connect(write=True) as db:
                previous = db.execute(
                    "SELECT data FROM shorts WHERE id=?", (str(short.project_id),)
                ).fetchone()
                if previous:
                    saved = Short.model_validate_json(previous[0])
                    short = short.model_copy(
                        update={
                            "layouts": saved.layouts,
                            "proposal_revision": saved.proposal_revision,
                            "title": saved.title,
                            "description": saved.description,
                            "thumbnail_us": saved.thumbnail_us
                            if saved.revision == short.revision
                            else None,
                            "review": saved.review
                            if saved.revision == short.revision
                            else "pending",
                        }
                    )
                if previous and request.template_id:
                    snap = store.project_snapshot(short.project_id)
                    short = current_short(saved, snap.project, snap.revision)
                db.execute(
                    "INSERT OR REPLACE INTO shorts VALUES (?,?)",
                    (str(short.project_id), short.model_dump_json()),
                )
            results.append(
                ProductionItem(
                    candidate_id=identifier,
                    short=short,
                    beat_aligned_cuts=matched,
                    broll_placements=broll_count,
                    warning=warning,
                )
            )
        except (ProjectError, ValidationError) as error:
            message = (
                error.errors()[0]["msg"]
                if isinstance(error, ValidationError)
                else str(error)
            )
            results.append(ProductionItem(candidate_id=identifier, error=message))
    return Production(items=tuple(results))


def whole_video(store, repo, body):
    """One source interval. No scouting job, ranking or generated-short duration floor."""
    project = store.export_snapshot(repo.project_id, body.plan.revision)
    asset = next((a for a in project.assets if a.id == body.asset_id), None)
    if (
        not asset
        or asset.kind != "video"
        or not asset.duration_us
        or not (body.plan.template_id or body.plan.recipe)
    ):
        raise InvalidEdit("Choose an imported video and production template.")
    raw = repo.input(asset.id, "transcript") or ""
    from hashlib import sha256

    candidate = Candidate(
        id=uuid5(
            project.id, f"whole/{asset.id}/{sha256(str(raw).encode()).hexdigest()}"
        ),
        asset_id=asset.id,
        start_us=0,
        end_us=asset.duration_us,
        score=0,
        components={},
        explanations=("Entire source video",),
        origin="custom",
    )
    settings = ProjectSettings(
        resolution=Resolution(
            width=body.plan.output.width, height=body.plan.output.height
        ),
        frame_rate=asset.frame_rate or project.settings.frame_rate,
    )
    short, *_ = _one(
        store, repo, None, candidate, project, asset, body.plan, settings, {}
    )
    with repo.connect(write=True) as db:
        row = db.execute(
            "SELECT data FROM shorts WHERE id=?", (str(short.project_id),)
        ).fetchone()
        if row:
            snap = store.project_snapshot(short.project_id)
            short = current_short(
                Short.model_validate_json(row[0]), snap.project, snap.revision
            )
        else:
            db.execute(
                "INSERT INTO shorts VALUES (?,?)",
                (str(short.project_id), short.model_dump_json()),
            )
    return Production(items=(ProductionItem(candidate_id=candidate.id, short=short),))

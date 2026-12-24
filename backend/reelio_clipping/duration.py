"""Adjust the outside edges of a generated cut without re-running production."""

from typing import Literal

from pydantic import ValidationError

from reelio_core.cut import clip_duration, clip_end, ordered_clips
from reelio_core.errors import InvalidEdit
from reelio_core.models import Project, Timeline
from reelio_core.visual import retain_visual
from reelio_render.ffmpeg import build_plan

from .models import Short
from .production import check_footage


def _audio(timeline, start, shift, end, delta):
    mix = timeline.audio
    if not mix:
        return None
    if mix.detached:
        raise InvalidEdit("Use the editor to adjust a cut with detached audio.")
    owned = set(timeline.production.layers) if timeline.production else set()
    tracks = []
    for track in mix.tracks:
        clips = []
        for clip in track.clips:
            if track.id in owned and track.role == "music" and clip.end == end:
                # Keep the backing track aligned with the end of the production.
                length = clip.length + delta
                clip = clip.model_copy(update={"duration_us": length})
            elif track.id in owned and track.role == "effects":
                at = clip.timeline_start_us
                if at > start or (track.name == "Edit accents" and at == start):
                    at += shift
                if at < 0 or at + clip.length > end + delta:
                    continue
                clip = clip.model_copy(update={"timeline_start_us": at})
            elif clip.end > end + delta:
                raise InvalidEdit("Shorten the extra audio track in the editor first.")
            clips.append(clip)
        tracks.append(track.model_copy(update={"clips": tuple(clips)}))
    return mix.model_copy(update={"tracks": tuple(tracks)})


def adjust_duration(
    project: Project,
    short: Short,
    edge: Literal["start", "end"],
    seconds: Literal[-1, 1],
) -> Timeline:
    timeline = project.timeline
    track = timeline.tracks[0] if timeline.tracks else None
    cuts = ordered_clips(track) if track else ()
    if not cuts or any(c.asset_id != short.asset_id for c in cuts):
        raise InvalidEdit("Select a generated cut from a single source video.")
    if any(
        clip_end(a) != b.timeline_start_us or a.source_end_us > b.source_start_us
        for a, b in zip(cuts, cuts[1:])
    ):
        raise InvalidEdit(
            "Use the editor to adjust a reordered cut or a cut with timeline gaps."
        )
    asset = next(a for a in project.assets if a.id == short.asset_id)
    start, end = cuts[0].timeline_start_us, clip_end(cuts[-1])
    delta = seconds * 1_000_000
    shift = delta if edge == "start" else 0
    if end - start + delta <= 0 or end - start + delta < short.minimum_us:
        raise InvalidEdit(
            f"Keep at least {short.minimum_us / 1e6:g} seconds of footage."
            if short.minimum_us
            else "Keep some footage in the short."
        )
    if cuts[0].source_start_us - shift < 0 or cuts[-1].source_end_us + delta - shift > (
        asset.duration_us or 0
    ):
        raise InvalidEdit(
            "There is less than one second of source footage available at this edge."
        )

    # Intersect the retained picture with the new window in playback time.
    # A second can span several quick cuts, including removed source pauses.
    clips = []
    for i, clip in enumerate(cuts):
        left = start - shift if i == 0 else max(start - shift, clip.timeline_start_us)
        right = (
            end + delta - shift
            if i == len(cuts) - 1
            else min(end + delta - shift, clip_end(clip))
        )
        if right <= left:
            continue
        clips.append(
            clip.model_copy(
                update={
                    "timeline_start_us": left + shift,
                    "source_start_us": clip.source_start_us
                    + left
                    - clip.timeline_start_us,
                    "source_end_us": clip.source_end_us + right - clip_end(clip),
                }
            )
        )
    by_id = {c.id: c for c in clips}
    transitions = []
    for transition in timeline.transitions:
        a, b = by_id.get(transition.from_clip_id), by_id.get(transition.to_clip_id)
        if a and b:
            duration = min(
                transition.duration_us, 2 * clip_duration(a), 2 * clip_duration(b)
            )
            transitions.append(transition.model_copy(update={"duration_us": duration}))

    production = timeline.production
    if production:
        joins = {c.timeline_start_us for c in clips[1:]}
        production = production.model_copy(
            update={
                "ramps": tuple(r for r in production.ramps if r.clip_id in by_id),
                "beat_cuts_us": tuple(
                    t + shift for t in production.beat_cuts_us if t + shift in joins
                ),
            }
        )

    scenes = []
    for scene in timeline.scenes:
        if scene.start_us >= end:
            scene = scene.model_copy(update={"start_us": scene.start_us + delta})
        elif scene.end_us > start:
            # Keep the authored local clock of overlaid B-roll when trimming.
            left = max(start, scene.start_us + shift)
            right = min(end + delta, scene.end_us + shift)
            if right <= left:
                continue
            scene = scene.model_copy(
                update={
                    "start_us": left,
                    "duration_us": right - left,
                    "content_offset_us": scene.content_offset_us
                    + left
                    - scene.start_us
                    - shift,
                    "content_duration_us": scene.content_duration_us
                    or scene.duration_us,
                }
            )
        scenes.append(scene)
    duration = max([end, *(s.end_us for s in timeline.scenes)])
    try:
        updated = Timeline.model_validate(
            {
                **dict(timeline),
                "tracks": (
                    track.model_copy(update={"clips": tuple(clips)}),
                    *timeline.tracks[1:],
                ),
                "camera": tuple(c for c in timeline.camera if c.clip_id in by_id),
                "visual": retain_visual(timeline, clips),
                "production": production,
                "scenes": tuple(scenes),
                "transitions": tuple(transitions),
                "audio": _audio(timeline, start, shift, duration, delta),
            }
        )
        # Revalidate nested scene and audio timing after moving the cut.
        updated = Timeline.model_validate(updated.model_dump())
        plan = build_plan(
            Project.model_validate({**dict(project), "timeline": updated})
        )
        if short.minimum_us:
            check_footage(plan)
        return updated
    except ValidationError as exc:
        raise InvalidEdit(exc.errors()[0]["msg"]) from exc

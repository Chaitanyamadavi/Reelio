"""Compile recipe choices into ordinary source-relative Reelio edits."""

import os
from bisect import bisect_left

from reelio_core.audio_models import SOUND_LENGTHS, AudioClip, AudioTrack
from reelio_core.camera import accent_motion, movement, pose_at
from reelio_core.errors import InvalidEdit
from reelio_core.motion_models import Transition
from reelio_core.recipe import SpeedRamp
from reelio_core.store import media_fingerprint
from reelio_render.analysis import analyze


def beat_grid(store, project_id, asset, recipe, assets, *, fallback_transients=False):
    if not recipe or not recipe.beat_sync:
        return ()
    source = (
        next((m for m in assets if m.id == recipe.music_id), None)
        if recipe.music_id
        else asset
    )
    if not source or not source.has_audio:
        if recipe.music_id:
            raise InvalidEdit("Choose an imported soundtrack with audio.")
        return ()
    path = store.media_path(project_id, source.id)
    version = media_fingerprint(path)
    analysis = analyze(
        path, (version[3], version[2]), os.environ.get("REELIO_FFMPEG", "ffmpeg")
    )
    if fallback_transients and not analysis.beats_us:
        return tuple(analysis.transients_us)
    return tuple(analysis.beats_us)


def shot_boundaries(start, end, signals, recipe=None):
    """Follow measured changes with enough room on both sides for a transition."""
    # Dense motion can register a change in every sample. Hold longer shots
    # for quieter treatments while retaining legacy shot detection thresholds.
    gap = (
        {
            "minimal": 4_000_000,
            "cinematic": 3_000_000,
            "balanced": 2_000_000,
            "aggressive": 1_000_000,
        }[recipe.intensity]
        if recipe
        else 800_000
    )
    if recipe and recipe.shot_interval_ms:
        # Prefer a nearby target scene boundary. A camera cut keeps every source
        # frame when the new footage has no suitable scene change.
        interval = recipe.shot_interval_ms * 1000
        points = []
        cursor = start
        while len(points) < 12 and cursor + interval <= end - 800_000:
            target = cursor + interval
            radius = min(500_000, interval // 4)
            candidates = (
                s.start_us
                for s in signals
                if s.cuts
                and abs(s.start_us - target) <= radius
                and cursor + 800_000 <= s.start_us <= end - 800_000
            )
            cursor = min(candidates, key=lambda p: abs(p - target), default=target)
            points.append(cursor)
        return points
    cursor = start
    points = []
    for signal in signals:
        if (
            signal.cuts
            and signal.start_us - cursor >= gap
            and end - signal.start_us >= min(gap, 1_500_000)
        ):
            cursor = signal.start_us
            points.append(cursor)
            if len(points) == 20:
                break
    return points


def rhythm_cuts(start, end, position, beats, signals, recipe, music_duration=None):
    """Choose spaced onsets in the correct source or looped music clock.

    Splitting continuous footage changes the camera angle without dropping
    source time, so dialogue, captions and user-selected boundaries stay intact.
    """
    if not recipe or not recipe.beat_sync or len(beats) < 4:
        return []
    gap = {"minimal": 6, "balanced": 3.2, "aggressive": 1.7, "cinematic": 4.8}[
        recipe.intensity
    ] * 1e6
    if recipe.shot_interval_ms:
        gap = recipe.shot_interval_ms * 1000
    left = position if music_duration else start
    right = left + end - start
    period = music_duration or max(right, 1)
    anchors = [
        s.start_us for s in signals if s.cuts or s.impact > 0.4 or s.reveal > 0.5
    ]
    chosen = []
    cursor = start
    for loop in range(left // period, (right - 1) // period + 1):
        offset = loop * period
        for beat in beats[bisect_left(beats, left - offset) :]:
            t = start + beat + offset - left
            if t > end - 1_000_000:
                break
            if t - cursor < gap * 0.8:
                continue
            i = bisect_left(anchors, t - 350_000)
            if (i < len(anchors) and anchors[i] <= t + 350_000) or t - cursor >= gap:
                chosen.append(t)
                cursor = t
                if len(chosen) >= 12:
                    return chosen
    return chosen


def animate(style, recipe):
    if recipe and recipe.caption:
        caption = recipe.caption
        style = style.model_copy(
            update={
                "x": caption.x,
                "y": caption.y,
                "font_size": caption.size,
                "colour": caption.colour,
                "font_weight": "bold" if caption.bold else "normal",
                "outline": caption.outline,
            }
        )
    if not recipe or recipe.typography == "template":
        return style
    return style.model_copy(
        update={
            "animation": recipe.typography,
            "duration_ms": 180 if recipe.intensity != "cinematic" else 320,
        }
    )


def camera_accent(camera, clip, peak, recipe, impact, index):
    length = clip.source_end_us - clip.source_start_us
    if length < 500_000 or len(camera.keyframes) > 84:
        return camera
    at = peak - clip.source_start_us
    if recipe.zoom > 1:
        camera = accent_motion(
            camera,
            at,
            recipe.zoom,
            180_000 if recipe.intensity == "aggressive" else 360_000,
        )
        if index % 2:
            # Change shot size on alternating cuts while retaining tracking poses.
            floor = 1 + (recipe.zoom - 1) * 0.48
            camera = camera.model_copy(
                update={
                    "transform": camera.transform.model_copy(update={"zoom": floor}),
                    "keyframes": tuple(
                        k.model_copy(update={"zoom": max(floor, k.zoom)})
                        for k in camera.keyframes
                    ),
                }
            )
    if recipe.shake and impact:
        left = max(0, min(at - 80_000, length - 240_000))
        shake = movement(
            clip,
            "impact-shake",
            start_us=clip.source_start_us + left,
            duration_us=240_000,
            intensity=recipe.shake,
        )
        points = {p.offset_us: p for p in camera.keyframes}
        for p in shake.keyframes:
            offset = left + p.offset_us
            base = pose_at(camera, clip.source_start_us + offset)
            points[offset] = p.model_copy(
                update={
                    "offset_us": offset,
                    "x": min(1, max(0, base.x + p.x - 0.5)),
                    "y": base.y,
                    "zoom": max(base.zoom, p.zoom),
                }
            )
        camera = camera.model_copy(
            update={"keyframes": tuple(points[k] for k in sorted(points))}
        )
    return camera


def direct(timeline, plan, signals, beats, dialogue):
    """Use the strongest measured moment per retained shot. Limit overlay work."""
    recipe = plan.recipe
    clips = timeline.tracks[0].clips
    cameras = {c.clip_id: c for c in timeline.camera}
    ramps = []
    transitions = []
    accents = []
    beat_cuts = []
    for i, clip in enumerate(clips):
        start, end = clip.source_start_us, clip.source_end_us
        local = [s for s in signals if start <= s.start_us < end]
        sample = max(
            local,
            key=lambda s: s.visual + s.impact + s.reveal + 0.2 * s.cuts,
            default=None,
        )
        peak = min(end - 1, sample.start_us + 500_000) if sample else (start + end) // 2
        action = bool(
            sample
            and (sample.visual > 0.065 or sample.impact > 0.18 or sample.reveal > 0.22)
        )
        talking = bool(sample and (sample.voice or sample.faces)) or any(
            asset == clip.asset_id and left < peak + 800_000 and right > peak - 800_000
            for asset, left, right in dialogue
        )
        if clip.id in cameras:
            cameras[clip.id] = camera_accent(
                cameras[clip.id], clip, peak, recipe, action and not talking, i
            )
        if (
            recipe.speed != "off"
            and not talking
            and action
            and end - start >= 2_000_000
            and not plan.facecam_id
        ):
            center = min(end - 950_000, max(start + 950_000, peak))
            if not any(
                asset == clip.asset_id
                and left < center + 800_000
                and right > center - 800_000
                for asset, left, right in dialogue
            ):
                ramps.append(
                    SpeedRamp(
                        clip_id=clip.id,
                        center_us=center,
                        strength=1
                        if recipe.speed == "slow_motion"
                        or recipe.intensity == "aggressive"
                        else 0.6,
                    )
                )
        cut = clip.timeline_start_us
        if i:
            prev = clips[i - 1]
            contiguous = (
                prev.timeline_start_us + prev.source_end_us - prev.source_start_us
                == cut
            )
            clock = cut if recipe.music_id else start
            if recipe.music_id:
                clock %= next(
                    t.clips[0].source_end_us
                    for t in timeline.audio.tracks
                    if t.role == "music"
                )
            if clock in beats:
                beat_cuts.append(cut)
            if (
                contiguous
                and recipe.transitions != "off"
                and min(prev.source_end_us - prev.source_start_us, end - start)
                >= 600_000
                and len(transitions) < 20
            ):
                kind = recipe.transitions
                if kind == "context":
                    kind = (
                        "crossfade"
                        if talking
                        else "fade_through_colour"
                        if recipe.intensity == "cinematic"
                        else "wipe"
                        if local and local[0].cuts
                        else "scale"
                        if action
                        else "crossfade"
                    )
                transitions.append(
                    Transition(
                        from_clip_id=prev.id,
                        to_clip_id=clip.id,
                        kind=kind,
                        duration_us=320_000
                        if recipe.intensity == "cinematic"
                        else 160_000
                        if action
                        else 240_000,
                    )
                )
        if recipe.sound_effects and not talking and (action or i) and len(accents) < 20:
            sound = "whoosh" if i else "impact"
            at = (
                cut
                if i
                else cut + min(peak - start, end - start - SOUND_LENGTHS[sound])
            )
            if (
                at >= cut
                and at + SOUND_LENGTHS[sound] <= cut + end - start
                and (not accents or accents[-1].end <= at)
            ):
                accents.append(
                    AudioClip(
                        sound=sound,
                        timeline_start_us=at,
                        source_end_us=SOUND_LENGTHS[sound],
                    )
                )
    mix = timeline.audio
    if accents:
        mix = mix.model_copy(
            update={
                "tracks": (
                    *mix.tracks,
                    AudioTrack(
                        name="Edit accents",
                        role="effects",
                        clips=tuple(accents),
                        gain_db=-15,
                    ),
                )
            }
        )
    if not recipe.ducking:
        mix = mix.model_copy(update={"ducking": None})
    return (
        timeline.model_copy(
            update={
                "audio": mix,
                "transitions": tuple(transitions),
                "camera": tuple(cameras.values()),
            }
        ),
        tuple(ramps),
        tuple(beat_cuts),
    )

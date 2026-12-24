from bisect import bisect_left
from math import cos, pi, sin
from uuid import UUID

from .camera_models import (
    Aspect,
    CameraEffect,
    CameraKeyframe,
    Ease,
    Framing,
    OutputLayout,
    Preset,
    Primitive,
    Region,
    Transform,
)
from .errors import InvalidEdit
from .models import Clip, MediaAsset, Project, Resolution, Timeline

PRESETS: dict[Preset, str] = {
    "clean-talking-head": "Stable composition with a gentle punch-in.",
    "dynamic-podcast": "Restrained, spaced punch-ins or tracked framing.",
    "cinematic-push-in": "Slow push-in with a smooth settle.",
    "beat-synced-montage": "Space short accents across confident recurring onsets.",
    "vertical-shorts": "Center or track the subject in a 9:16 canvas.",
    "product-focus": "An animated focus shift within the product source.",
    "minimal-documentary": "Steady, lightly animated documentary framing.",
}
DEFAULT_MOVEMENT: dict[Preset, Primitive] = {
    "clean-talking-head": "punch-in",
    "dynamic-podcast": "punch-in",
    "cinematic-push-in": "slow-zoom",
    "beat-synced-montage": "impact-shake",
    "vertical-shorts": "return",
    "product-focus": "focus-shift",
    "minimal-documentary": "ken-burns",
}
RATIOS: dict[Aspect, tuple[int, int]] = {
    "16:9": (16, 9),
    "9:16": (9, 16),
    "1:1": (1, 1),
    "4:5": (4, 5),
    "2:3": (2, 3),
    "3:2": (3, 2),
    "4:3": (4, 3),
    "21:9": (7, 3),
}


def output_resolution(base: Resolution, aspect: Aspect | None) -> Resolution:
    if aspect is None:
        return base
    ratio = RATIOS[aspect]
    longest, shortest = max(base.width, base.height), min(base.width, base.height)
    units = max(2, min(longest // max(ratio), shortest // min(ratio)) // 2 * 2)
    return Resolution(width=ratio[0] * units, height=ratio[1] * units)


def camera_target(project: Project, clip_id: UUID) -> tuple[Clip, MediaAsset]:
    assets = {asset.id: asset for asset in project.assets}
    for track in project.timeline.tracks:
        for clip in track.clips:
            if clip.id == clip_id:
                asset = assets[clip.asset_id]
                if asset.kind != "video" or asset.duration_us is None:
                    raise InvalidEdit(
                        "Camera effects require video with a known duration."
                    )
                return clip, asset
    raise InvalidEdit("The target picture clip does not exist.")


def replace_camera(project: Project, effect: CameraEffect) -> Timeline:
    clip, asset = camera_target(project, effect.clip_id)
    if effect.end_us > asset.duration_us:
        raise InvalidEdit("The camera effect extends beyond the source asset.")
    effects = tuple(item for item in project.timeline.camera if item.clip_id != clip.id)
    return Timeline.model_validate(
        {**dict(project.timeline), "camera": (*effects, effect)}
    )


def ease(ratio: float, style: Ease) -> float:
    if style == "ease_in":
        return ratio * ratio
    if style == "ease_out":
        return 1 - (1 - ratio) ** 2
    if style == "ease_in_out":
        return ratio * ratio * (3 - 2 * ratio)
    return ratio


def pose_at(effect: CameraEffect, source_us: int) -> Transform:
    offset = source_us - effect.start_us
    if offset < 0 or source_us >= effect.end_us:
        return effect.transform
    fields = ("x", "y", "zoom", "rotation")
    points = effect.keyframes
    index = bisect_left([point.offset_us for point in points], offset)
    if index == len(points):
        return Transform(
            **{
                field: getattr(points[-1] if points else effect.transform, field)
                for field in fields
            }
        )
    high = points[index]
    low = points[index - 1] if index else effect.transform
    start = points[index - 1].offset_us if index else 0
    fraction = (
        ease((offset - start) / (high.offset_us - start), high.easing)
        if high.offset_us > start
        else 1
    )
    return Transform(
        **{
            field: getattr(low, field) * (1 - fraction)
            + getattr(high, field) * fraction
            for field in fields
        }
    )


def bound(value: float, lower: float = 0, upper: float = 1) -> float:
    return max(lower, min(upper, value))


def frame_crop(
    source_width: int,
    source_height: int,
    width: int,
    height: int,
    effect: CameraEffect,
    pose: Transform,
) -> tuple[float, float, float, float]:
    """Map an upright source rectangle into the output canvas before rotation."""
    region = effect.region
    region_w, region_h = source_width * region.width, source_height * region.height
    aspect = width / height
    base_w, base_h = min(region_w, region_h * aspect), min(region_h, region_w / aspect)
    angle = abs(pose.rotation) * pi / 180
    safety = cos(angle) + sin(angle) * max(aspect, 1 / aspect)
    crop_w, crop_h = base_w / (pose.zoom * safety), base_h / (pose.zoom * safety)
    desired_x = source_width * pose.x - effect.anchor_x * crop_w
    desired_y = source_height * pose.y - effect.anchor_y * crop_h
    x, y = source_width * region.x, source_height * region.y
    return (
        bound(desired_x, x, x + region_w - crop_w),
        bound(desired_y, y, y + region_h - crop_h),
        crop_w,
        crop_h,
    )


def movement(
    clip: Clip,
    primitive: Primitive,
    *,
    intensity: float = 0.4,
    duration_us: int | None = None,
    easing: Ease = "ease_in_out",
    framing: Framing = "center",
    start_us: int | None = None,
) -> CameraEffect:
    start = clip.source_start_us if start_us is None else start_us
    duration = min(
        duration_us or clip.source_end_us - start, clip.source_end_us - start
    )
    if start < clip.source_start_us or duration < 2:
        raise InvalidEdit("Choose a camera range inside the clip.")
    zoom = 1 + intensity * 0.55
    delta = intensity * 0.15
    center = Transform()
    punched = Transform(zoom=zoom)
    left, right = (
        Transform(x=0.5 - delta, zoom=zoom),
        Transform(x=0.5 + delta, zoom=zoom),
    )
    near, far = Transform(y=0.5 - delta, zoom=zoom), Transform(y=0.5 + delta, zoom=zoom)
    poses: dict[Primitive, tuple[Transform, Transform]] = {
        "punch-in": (center, punched),
        "punch-out": (punched, center),
        "slow-zoom": (center, punched),
        "horizontal-pan": (left, right),
        "vertical-pan": (near, far),
        "focus-shift": (center, Transform(x=0.5 + delta, y=0.5 - delta, zoom=zoom)),
        "ken-burns": (left, Transform(x=right.x, y=far.y, zoom=zoom + delta)),
        "impact-shake": (center, center),
        "return": (punched, center),
    }
    first, last = poses[primitive]
    points = [(0, first), (duration, last)]
    if primitive == "impact-shake" and duration >= 5:
        points = [
            (0, center),
            (
                duration // 5,
                Transform(x=0.5 - delta / 3, zoom=1 + delta, rotation=2 * intensity),
            ),
            (
                duration * 2 // 5,
                Transform(x=0.5 + delta / 4, zoom=1 + delta, rotation=-1.5 * intensity),
            ),
            (duration, center),
        ]
    if primitive == "punch-in" and duration >= 3:
        points.insert(1, (min(duration // 3, 360_000), last))
    return CameraEffect(
        clip_id=clip.id,
        start_us=start,
        end_us=clip.source_end_us,
        framing=framing,
        transform=center,
        keyframes=tuple(
            CameraKeyframe(**dict(pose), offset_us=offset, easing=easing)
            for offset, pose in points
        ),
    )


def audio_accents(
    clip: Clip,
    events: list[int],
    *,
    spacing_us: int,
    intensity: float,
    primitive: Primitive = "punch-in",
) -> CameraEffect:
    points = [CameraKeyframe(offset_us=0)]
    previous = clip.source_start_us - spacing_us
    for source_us in events:
        if (
            source_us - previous < spacing_us
            or not clip.source_start_us < source_us < clip.source_end_us - 520_000
        ):
            continue
        offset = source_us - clip.source_start_us
        points.extend(
            (
                CameraKeyframe(offset_us=offset),
                CameraKeyframe(
                    offset_us=offset + 90_000,
                    zoom=1 + 0.27 * intensity,
                    x=0.5
                    + (
                        0.04 * intensity
                        if primitive == "focus-shift"
                        else 0.02 * intensity
                        if primitive == "impact-shake"
                        else 0
                    ),
                    rotation=1.5 * intensity if primitive == "impact-shake" else 0,
                ),
                CameraKeyframe(offset_us=offset + 500_000),
            )
        )
        previous = source_us
        if len(points) >= 91:
            break
    return CameraEffect(
        clip_id=clip.id,
        start_us=clip.source_start_us,
        end_us=clip.source_end_us,
        keyframes=tuple(points),
    )


def apply_layout(project: Project, aspect: Aspect, layout: OutputLayout) -> Project:
    """Project one immutable cut onto an output canvas without editing history."""
    timeline = project.timeline
    camera = timeline.camera
    if layout.framing == "fit":
        # Fit controls the base crop. Retain intentional zoom animation.
        camera = tuple(
            effect.model_copy(update={"framing": "fit", "region": Region()})
            for effect in camera
            if any(frame.zoom != 1 for frame in effect.keyframes)
        )
    elif layout.framing in {"fill", "split"}:
        effects = {effect.clip_id: effect for effect in camera}

        def zoom_frames(clip):
            effect = effects.get(clip.id)
            if not effect:
                return ()
            return tuple(
                frame.model_copy(
                    update={
                        "x": layout.x,
                        "y": layout.y,
                        "offset_us": effect.start_us
                        + frame.offset_us
                        - clip.source_start_us,
                    }
                )
                for frame in effect.keyframes
                if clip.source_start_us
                <= effect.start_us + frame.offset_us
                <= clip.source_end_us
            )

        camera = tuple(
            CameraEffect(
                clip_id=clip.id,
                start_us=clip.source_start_us,
                end_us=clip.source_end_us,
                framing="split" if layout.framing == "split" else "manual",
                transform=Transform(x=layout.x, y=layout.y),
                keyframes=zoom_frames(clip),
            )
            for track in timeline.tracks
            for clip in track.clips
        )
    text = timeline.text
    if layout.caption_y is not None:
        text = tuple(
            cue.model_copy(
                update={"style": cue.style.model_copy(update={"y": layout.caption_y})}
            )
            if cue.asset_id is not None
            else cue
            for cue in text
        )
    return project.model_copy(
        update={
            "timeline": timeline.model_copy(
                update={"output_aspect_ratio": aspect, "camera": camera, "text": text}
            )
        }
    )


def accent_motion(
    effect: CameraEffect, at: int, zoom: float, attack: int
) -> CameraEffect:
    """Insert a short zoom at a clip-relative peak without moving the source clock."""
    length = effect.end_us - effect.start_us
    at = min(length - 1, max(1, at))
    start, end = max(0, at - attack), min(length, at + 850_000)
    points = {
        p.offset_us: p
        for p in effect.keyframes
        if p.offset_us < start or p.offset_us > end
    }
    for offset in (start, at, min(end - 1, at + 240_000), end):
        pose = pose_at(effect, effect.start_us + min(length - 1, offset))
        points[offset] = CameraKeyframe(
            offset_us=offset,
            x=pose.x,
            y=pose.y,
            rotation=pose.rotation,
            zoom=zoom if start < offset < end else pose.zoom,
        )
    if len(points) > 96:
        raise InvalidEdit("Reduce camera keyframes before inserting a punch-in.")
    return CameraEffect.model_validate(
        {**dict(effect), "keyframes": tuple(points[k] for k in sorted(points))}
    )

"""Non-destructive canvas projections on an immutable project snapshot."""

from math import sqrt
from uuid import UUID

from pydantic import model_validator

from .camera import RATIOS, output_resolution
from .camera_models import CameraEffect, Canvas, FramingOverride, Region, Transform
from .errors import InvalidEdit
from .models import Project, Resolution
from .schema import SchemaV1
from .visual_models import VideoBackground


class CanvasChange(SchemaV1):
    canvas: Canvas | None = None
    clip_id: UUID | None = None
    framing: FramingOverride | None = None
    reset: bool = False
    background: VideoBackground | None = None
    clear_background: bool = False

    @model_validator(mode="after")
    def scope(self):
        if self.clip_id and (self.canvas or self.background or self.clear_background):
            raise ValueError("Only framing can be adjusted per clip.")
        if self.background and self.clear_background or self.reset and self.framing:
            raise ValueError("Choose one operation per setting.")
        if not (
            self.canvas
            or self.framing
            or self.reset
            or self.background
            or self.clear_background
        ):
            raise ValueError("Select a canvas change.")
        return self


def canvas_size(project: Project, canvas: Canvas | None = None) -> Resolution:
    timeline = project.timeline
    settings = canvas or timeline.canvas
    if not settings:
        vertical = timeline.background or timeline.production
        if vertical:
            return Resolution(width=vertical.width, height=vertical.width * 16 // 9)
        return output_resolution(
            project.settings.resolution, timeline.output_aspect_ratio
        )
    if settings.aspect == "custom":
        return Resolution(width=settings.width, height=settings.height)
    if settings.aspect == "original":
        assets = {
            a.id: a.resolution
            for a in project.assets
            if a.kind == "video" and a.resolution
        }
        clips = (
            sorted(timeline.tracks[0].clips, key=lambda c: c.timeline_start_us)
            if timeline.tracks
            else []
        )
        source = next(
            (assets[c.asset_id] for c in clips if c.asset_id in assets),
            project.settings.resolution,
        )
        w, h = source.width, source.height
        scale = min(
            (settings.edge / min(w, h)) if settings.edge else 1,
            3840 / max(w, h),
            sqrt(8294400 / (w * h)),
        )
        return Resolution(
            width=max(2, int(w * scale + 1e-7) // 2 * 2),
            height=max(2, int(h * scale + 1e-7) // 2 * 2),
        )
    a, b = RATIOS[settings.aspect]
    unit = 2 * round((settings.edge or 1080) / min(a, b) / 2)
    return Resolution(width=a * unit, height=b * unit)


def canvas_edit(project, change: CanvasChange):
    timeline = project.timeline
    canvas = change.canvas or timeline.canvas
    updates = {}
    if change.clip_id:
        found = False
        tracks = []
        for track in timeline.tracks:
            clips = []
            for c in track.clips:
                if c.id == change.clip_id:
                    found = True
                    c = c.model_copy(
                        update={"framing": None if change.reset else change.framing}
                    )
                clips.append(c)
            tracks.append(track.model_copy(update={"clips": tuple(clips)}))
        if not found:
            raise InvalidEdit("Select a clip on the timeline.")
        updates["tracks"] = tuple(tracks)
    elif change.framing or change.reset:
        if not canvas:
            size = canvas_size(project)
            canvas = Canvas(aspect="custom", width=size.width, height=size.height)
        canvas = canvas.model_copy(
            update={"framing": change.framing or FramingOverride()}
        )
    if change.background or change.clear_background:
        updates["background"] = change.background
    return timeline.model_copy(update={**updates, "canvas": canvas})


def camera_for(clip, frame, effect):
    if not frame or frame.mode == "inherit" or effect and effect.framing == "split":
        return effect
    if frame.mode == "smart":
        if clip.subject_path:
            return clip.subject_path
        if effect and effect.framing in ("subject", "face"):
            return effect
    if frame.mode in ("smart", "fill"):
        if effect:
            return effect.model_copy(
                update={
                    "framing": "center",
                    "transform": effect.transform.model_copy(
                        update={"x": 0.5, "y": 0.5}
                    ),
                    "keyframes": tuple(
                        k.model_copy(update={"x": 0.5, "y": 0.5})
                        for k in effect.keyframes
                    ),
                }
            )
        return CameraEffect(
            clip_id=clip.id,
            start_us=clip.source_start_us,
            end_us=clip.source_end_us,
            transform=Transform(),
        )
    if frame.mode == "fit" and effect:
        return effect.model_copy(update={"framing": "fit", "region": Region()})
    return None

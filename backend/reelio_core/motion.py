from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ValidationError

from .errors import InvalidEdit
from .models import Project, Timeline
from .motion_models import (
    Animation,
    MotionElement,
    MotionKind,
    MotionProperties,
    Transform,
    Transition,
)
from .visual import retain_visual

PresetName = Literal[
    "cinematic_title",
    "minimal_lower_third",
    "animated_statistic",
    "product_feature_card",
    "logo_reveal",
    "browser_showcase",
    "callout_animation",
    "editorial_chapter",
    "portrait_credit",
]

PRESETS = {
    "cinematic_title": (
        "Cinematic title",
        "title_card",
        "fade_in",
        Transform(),
        MotionProperties(text="Cinematic title"),
    ),
    "minimal_lower_third": (
        "Minimal lower third",
        "lower_third",
        "slide",
        Transform(x=8, y=85, width=52, height=16, anchor_x=0),
        MotionProperties(text="Speaker name"),
    ),
    "animated_statistic": (
        "Animated statistic",
        "counter",
        "pop_in",
        Transform(width=50, height=22),
        MotionProperties(text="Statistic"),
    ),
    "product_feature_card": (
        "Product feature card",
        "title_card",
        "spring",
        Transform(width=54, height=29),
        MotionProperties(text="Feature", subtitle="Describe the feature"),
    ),
    "logo_reveal": (
        "Logo reveal",
        "image_overlay",
        "mask_reveal",
        Transform(width=38, height=28),
        MotionProperties(),
    ),
    "browser_showcase": (
        "Browser showcase",
        "browser_window",
        "reveal",
        Transform(width=75, height=60),
        MotionProperties(text="Browser showcase"),
    ),
    "callout_animation": (
        "Callout animation",
        "callout",
        "bounce",
        Transform(width=42, height=16),
        MotionProperties(text="Callout"),
    ),
    "editorial_chapter": (
        "Editorial chapter",
        "title_card",
        "reveal",
        Transform(x=50, y=44, width=78, height=26),
        MotionProperties(
            text="A closer look",
            subtitle="Chapter one",
            font_family="DejaVu Serif",
            background="#18212E",
            colour="#FFF7E9",
            accent="#DFB984",
            font_size=56,
        ),
    ),
    "portrait_credit": (
        "Portrait credit",
        "lower_third",
        "slide",
        Transform(x=8, y=80, width=72, height=13, anchor_x=0),
        MotionProperties(
            text="Presenter",
            subtitle="Field notes",
            font_family="DejaVu Serif",
            background="#202B38",
            colour="#F8F3EA",
            accent="#DFB984",
            font_size=46,
        ),
    ),
}


class PresetInfo(BaseModel):
    name: PresetName
    label: str
    kind: MotionKind


class MotionReceipt(BaseModel):
    revision: int
    motion_count: int
    transition_count: int
    element_id: UUID | None = None


def _validate(project: Project, **changes) -> Timeline:
    try:
        if "motion" in changes:
            changes["visual"] = retain_visual(
                project.timeline,
                (clip for track in project.timeline.tracks for clip in track.clips),
                motion=changes["motion"],
            )
        timeline = Timeline.model_validate({**dict(project.timeline), **changes})
        Project.model_validate({**dict(project), "timeline": timeline})
        return timeline
    except ValidationError as error:
        raise InvalidEdit(
            error.errors()[0]["msg"].removeprefix("Value error, ")
        ) from error


def add_motion(project: Project, element: MotionElement) -> Timeline:
    return _validate(project, motion=(*project.timeline.motion, element))


def edit_motion(
    project: Project, element_id: UUID, changes: dict[str, object]
) -> Timeline:
    elements = list(project.timeline.motion)
    for index, item in enumerate(elements):
        if item.id != element_id:
            continue
        try:
            elements[index] = MotionElement.model_validate({**dict(item), **changes})
        except ValidationError as error:
            raise InvalidEdit(
                error.errors()[0]["msg"].removeprefix("Value error, ")
            ) from error
        return _validate(project, motion=tuple(elements))
    raise InvalidEdit("Motion element not found.")


def delete_motion(project: Project, element_id: UUID) -> Timeline:
    remaining = tuple(item for item in project.timeline.motion if item.id != element_id)
    if len(remaining) == len(project.timeline.motion):
        raise InvalidEdit("Motion element not found.")
    return _validate(project, motion=remaining)


def add_transition(project: Project, transition: Transition) -> Timeline:
    return _validate(project, transitions=(*project.timeline.transitions, transition))


def delete_transition(project: Project, transition_id: UUID) -> Timeline:
    remaining = tuple(
        item for item in project.timeline.transitions if item.id != transition_id
    )
    if len(remaining) == len(project.timeline.transitions):
        raise InvalidEdit("Transition not found.")
    return _validate(project, transitions=remaining)


def make_preset(
    name: PresetName,
    start_us: int,
    end_us: int,
    *,
    text: str | None = None,
    properties: MotionProperties | None = None,
    transform: Transform | None = None,
    animation_duration_us: int | None = None,
    layer: int = 0,
) -> MotionElement:
    _label, kind, primitive, default_transform, default_properties = PRESETS[name]
    duration = end_us - start_us
    if duration <= 0:
        raise InvalidEdit("Motion end must be later than its start.")
    props = properties or default_properties
    if text is not None:
        props = MotionProperties.model_validate({**dict(props), "text": text})
    fades_out = name in {"editorial_chapter", "portrait_credit"}
    entry_limit = max(1, duration * 2 // 3) if fades_out else duration
    entry_duration = animation_duration_us or min(450_000, entry_limit)
    exit_duration = min(250_000, duration - entry_duration)
    try:
        animations = (Animation(kind=primitive, duration_us=entry_duration),)
        if fades_out and exit_duration > 0:
            animations += (
                Animation(kind="fade_out", edge="end", duration_us=exit_duration),
            )
        return MotionElement(
            kind=kind,
            start_us=start_us,
            end_us=end_us,
            layer=layer,
            properties=props,
            transform=transform or default_transform,
            animations=animations,
        )
    except ValidationError as error:
        raise InvalidEdit(
            error.errors()[0]["msg"].removeprefix("Value error, ")
        ) from error

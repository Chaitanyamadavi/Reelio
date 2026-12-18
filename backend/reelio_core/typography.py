from collections import defaultdict
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ValidationError

from .errors import InvalidEdit
from .models import (
    Colour,
    FontSize,
    Keywords,
    Project,
    TextElement,
    TextStyle,
    TimedText,
    Timeline,
    word_spans,
)
from .visual import retain_visual

Preset = Literal[
    "minimal", "cinematic", "bold", "podcast", "keyword_highlight", "karaoke"
]

PRESETS: dict[Preset, TextStyle] = {
    "minimal": TextStyle(),
    "cinematic": TextStyle(font_size=44, outline=3, shadow=2, y=86),
    "bold": TextStyle(font_size=62, font_weight="bold", outline=4),
    "podcast": TextStyle(
        font_size=50, font_weight="bold", background="#202038", outline=2
    ),
    "keyword_highlight": TextStyle(
        font_size=50, font_weight="bold", effect="highlight"
    ),
    "karaoke": TextStyle(
        font_size=50, font_weight="bold", effect="karaoke", accent="#60F0C0"
    ),
}


def caption_style(
    preset: Preset,
    font_size: FontSize | None = None,
    accent: Colour | None = None,
    keywords: Keywords = (),
) -> TextStyle:
    options = {
        key: value
        for key, value in {"font_size": font_size, "accent": accent}.items()
        if value is not None
    }
    return TextStyle.model_validate(
        {**dict(PRESETS[preset]), **options, "keywords": keywords}
    )


def _timeline(project: Project, elements: tuple[TextElement, ...]) -> Timeline:
    try:
        visual = retain_visual(
            project.timeline,
            (clip for track in project.timeline.tracks for clip in track.clips),
            text=elements,
        )
        timeline = Timeline.model_validate(
            {**dict(project.timeline), "text": elements, "visual": visual}
        )
        Project.model_validate({**dict(project), "timeline": timeline})
    except ValidationError as error:
        raise InvalidEdit(
            error.errors()[0]["msg"].removeprefix("Value error, ")
        ) from error
    return timeline


def add_text(project: Project, element: TextElement) -> Timeline:
    return _timeline(project, (*project.timeline.text, element))


def edit_text(
    project: Project, element_id: UUID, changes: dict[str, object]
) -> Timeline:
    items = list(project.timeline.text)
    for index, item in enumerate(items):
        if item.id != element_id:
            continue
        try:
            if "text" in changes and changes["text"] != item.text:
                changes = {**changes, "words": ()}
            if "start_us" in changes or "end_us" in changes:
                new_start = changes.get("start_us", item.start_us)
                new_end = changes.get("end_us", item.end_us)
                if new_start != item.start_us or new_end != item.end_us:
                    changes = {**changes, "words": ()}
            style = changes.get("style", item.style)
            if (
                changes.get("words") == ()
                and isinstance(style, TextStyle)
                and (style.effect != "none" or style.accents)
            ):
                changes = {
                    **changes,
                    "style": style.model_copy(update={"effect": "none", "accents": ()}),
                }
            items[index] = TextElement.model_validate({**dict(item), **changes})
        except ValidationError as error:
            raise InvalidEdit(
                error.errors()[0]["msg"].removeprefix("Value error, ")
            ) from error
        return _timeline(project, tuple(items))
    raise InvalidEdit("Text element not found.")


def delete_text(project: Project, element_id: UUID) -> Timeline:
    remaining = tuple(item for item in project.timeline.text if item.id != element_id)
    if remaining == project.timeline.text:
        raise InvalidEdit("Text element not found.")
    return _timeline(project, remaining)


def generate_captions(
    project: Project,
    asset_id: UUID,
    segments: tuple[TimedText, ...],
    style: TextStyle,
    replace: bool,
) -> Timeline:
    if not segments:
        raise InvalidEdit("The transcript contains no speech segments.")
    if style.effect != "none" and any(not segment.words for segment in segments):
        raise InvalidEdit(
            "Timed highlighting requires word timings for all selected segments."
        )
    new = tuple(
        TextElement(
            asset_id=asset_id,
            text=segment.text,
            start_us=segment.start_us,
            end_us=segment.end_us,
            words=segment.words,
            style=style,
        )
        for segment in segments
    )
    previous = project.timeline.text
    if replace:
        previous = tuple(item for item in previous if item.asset_id != asset_id)
    elif any(item.asset_id == asset_id for item in previous):
        raise InvalidEdit(
            "The asset already has captions. Enable replacement to regenerate them."
        )
    return _timeline(project, (*previous, *new))


class TypographyReceipt(BaseModel):
    revision: int
    text_count: int
    element_id: UUID | None = None


class TextOccurrence(TimedText):
    element_id: UUID
    clip_id: UUID | None = None
    style: TextStyle


def resolve_text(timeline: Timeline) -> tuple[TextOccurrence, ...]:
    clips_by_asset = defaultdict(list)
    for track in timeline.tracks:
        for clip in track.clips:
            clips_by_asset[clip.asset_id].append(clip)

    result = []
    for item in timeline.text:
        data = {
            "element_id": item.id,
            "style": item.style,
            "text": item.text,
            "start_us": item.start_us,
            "end_us": item.end_us,
            "words": item.words,
        }
        if item.asset_id is None:
            result.append(TextOccurrence(**data))
            continue
        spans = word_spans(item.text, item.words)
        for clip in clips_by_asset[item.asset_id]:
            start = max(item.start_us, clip.source_start_us)
            end = min(item.end_us, clip.source_end_us)
            if start >= end:
                continue
            offset = clip.timeline_start_us - clip.source_start_us
            visible = [
                (word, span)
                for word, span in zip(item.words, spans)
                if word.start_us < end and word.end_us > start
            ]
            cropped = (start, end) != (item.start_us, item.end_us)
            if cropped and item.words and not visible:
                continue
            text = item.text
            if cropped and visible:
                text = text[visible[0][1][0] : visible[-1][1][1]]
            style = item.style
            if cropped and visible and style.accents:
                first = spans.index(visible[0][1])
                style = style.model_copy(
                    update={
                        "accents": tuple(
                            accent.model_copy(update={"index": accent.index - first})
                            for accent in style.accents
                            if first <= accent.index < first + len(visible)
                        )
                    }
                )
            words = tuple(
                word.model_copy(
                    update={
                        "start_us": max(start, word.start_us) + offset,
                        "end_us": min(end, word.end_us) + offset,
                    }
                )
                for word, _span in visible
            )
            result.append(
                TextOccurrence(
                    **{
                        **data,
                        "clip_id": clip.id,
                        "style": style,
                        "text": text,
                        "start_us": start + offset,
                        "end_us": end + offset,
                        "words": words,
                    }
                )
            )
    return tuple(sorted(result, key=lambda item: item.start_us))

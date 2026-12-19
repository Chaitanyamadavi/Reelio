"""Revision-bound edits for a single, already generated source cut."""

from uuid import UUID

from pydantic import Field, ValidationError

from reelio_core.camera import accent_motion
from reelio_core.errors import InvalidEdit
from reelio_core.models import TextElement, TextStyle, Timeline
from reelio_core.schema import SchemaV1, Timestamp


class Punch(SchemaV1):
    offset_us: Timestamp
    zoom: float = Field(ge=1, le=2)
    attack_ms: int = Field(ge=0, le=1500)


class Treatment(SchemaV1):
    styles: dict[UUID, TextStyle] = Field(default_factory=dict, max_length=800)
    punch: Punch | None = None
    addition: TextElement | None = None

    def apply(self, project):
        timeline = project.timeline
        if len(timeline.tracks) != 1 or len(timeline.tracks[0].clips) != 1:
            raise InvalidEdit("Use the full timeline for multi-clip changes.")
        clip = timeline.tracks[0].clips[0]
        known = {cue.id for cue in timeline.text if cue.asset_id == clip.asset_id}
        if self.styles.keys() - known:
            raise InvalidEdit("A caption is outside this draft.")
        camera = timeline.camera
        if self.punch:
            p = self.punch
            if not camera or p.offset_us >= clip.source_end_us - clip.source_start_us:
                raise InvalidEdit("Choose a punch-in inside the draft.")
            camera = tuple(
                accent_motion(
                    effect,
                    clip.source_start_us - effect.start_us + p.offset_us,
                    p.zoom,
                    max(1, p.attack_ms * 1000),
                )
                if effect.clip_id == clip.id
                else effect
                for effect in camera
            )
        try:
            text = tuple(
                TextElement.model_validate({**dict(c), "style": self.styles[c.id]})
                if c.id in self.styles
                else c
                for c in timeline.text
            )
            if self.addition:
                cue = self.addition
                if (
                    cue.asset_id != clip.asset_id
                    or not clip.source_start_us
                    <= cue.start_us
                    < cue.end_us
                    <= clip.source_end_us
                ):
                    raise InvalidEdit("Place the caption inside this draft.")
                text += (cue,)
            updated = Timeline.model_validate(
                {**dict(timeline), "text": text, "camera": camera}
            )
        except ValidationError as error:
            raise InvalidEdit(error.errors()[0]["msg"]) from error
        if updated == timeline:
            raise InvalidEdit(
                "No matching changes. Choose a caption, a different style or a punch-in."
            )
        return updated

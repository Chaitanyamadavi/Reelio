from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from .audio_models import SOUND_LENGTHS, AudioMix
from .battle import Board
from .camera_models import Aspect, CameraEffect, Canvas, FramingOverride, OutputLayout
from .motion_models import MotionElement, Transition
from .recipe import EditRecipe, SpeedRamp
from .scene_models import Brand, Scene, Storyboard
from .schema import MAX_TIMESTAMP_US
from .schema import Colour as Colour
from .schema import Duration as Duration
from .schema import SchemaV1 as SchemaV1
from .schema import Timestamp as Timestamp
from .visual_models import VideoBackground, VisualSettings

PositiveInt = Annotated[int, Field(strict=True, gt=0, le=2**31 - 1)]
Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
Filename = Annotated[str, StringConstraints(min_length=1, max_length=255)]
MediaKind = Literal["video", "audio", "image"]


class Resolution(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    width: PositiveInt
    height: PositiveInt


class FrameRate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    numerator: PositiveInt
    denominator: PositiveInt


class ProjectSettings(SchemaV1):
    resolution: Resolution = Field(
        default_factory=lambda: Resolution(width=1920, height=1080)
    )
    frame_rate: FrameRate = Field(
        default_factory=lambda: FrameRate(numerator=30, denominator=1)
    )


class MediaAsset(SchemaV1):
    id: UUID = Field(default_factory=uuid4)
    filename: Filename
    kind: MediaKind
    duration_us: Duration | None = None
    resolution: Resolution | None = None
    frame_rate: FrameRate | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    has_audio: bool = False
    container: (
        Annotated[str, StringConstraints(max_length=64, pattern=r"^[a-z0-9_,]+$")]
        | None
    ) = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def validate_metadata(self) -> "MediaAsset":
        if self.kind == "image" and (
            self.duration_us is not None or self.frame_rate is not None
        ):
            raise ValueError("still images have no duration or frame rate")
        if self.kind == "audio" and (
            self.resolution or self.frame_rate or self.video_codec
        ):
            raise ValueError("audio assets have no visual metadata")
        if self.kind == "audio" and not self.has_audio:
            raise ValueError("audio assets must have an audio stream")
        if self.audio_codec and not self.has_audio:
            raise ValueError("an audio codec requires an audio stream")
        if self.kind == "image" and self.has_audio:
            raise ValueError("still images have no audio stream")
        return self


class Clip(SchemaV1):
    framing: FramingOverride | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    subject_path: CameraEffect | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    id: UUID = Field(default_factory=uuid4)
    asset_id: UUID
    source_start_us: Timestamp
    source_end_us: Duration
    timeline_start_us: Timestamp

    @model_validator(mode="after")
    def validate_time_range(self) -> "Clip":
        if self.source_end_us <= self.source_start_us:
            raise ValueError("source_end_us must be greater than source_start_us")
        if (
            self.timeline_start_us + self.source_end_us - self.source_start_us
            > MAX_TIMESTAMP_US
        ):
            raise ValueError("clip timeline end exceeds the supported timestamp range")
        return self


class Track(SchemaV1):
    id: UUID = Field(default_factory=uuid4)
    name: Name
    clips: tuple[Clip, ...] = ()


TextContent = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]


def validate_font_family(value: str) -> str:
    if any(not (character.isalnum() or character in " _-") for character in value):
        raise ValueError(
            "Use an installed font family name without punctuation or paths."
        )
    return value


FontFamily = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=80),
    AfterValidator(validate_font_family),
]
FontSize = Annotated[int, Field(strict=True, ge=8, le=180)]
Percent = Annotated[int, Field(strict=True, ge=0, le=100)]
Stroke = Annotated[int, Field(strict=True, ge=0, le=12)]
Keyword = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
]
Keywords = Annotated[tuple[Keyword, ...], Field(max_length=30)]


Animation = Literal["none", "fade", "pop", "slide", "reveal"]
AnimationMs = Annotated[int, Field(strict=True, ge=40, le=2000)]


class WordAccent(SchemaV1):
    index: Annotated[int, Field(strict=True, ge=0, le=2048)]
    colour: Colour | None = None
    scale: Annotated[int, Field(strict=True, ge=60, le=180)] = 125
    glow: Stroke = 0
    animation: Animation = "pop"
    duration_ms: AnimationMs = 180


class TextStyle(SchemaV1):
    accents: Annotated[tuple[WordAccent, ...], Field(max_length=256)] = ()
    animation: Animation = "none"
    duration_ms: AnimationMs = 200
    glow: Stroke = 0
    font_family: FontFamily = "DejaVu Sans"
    font_size: FontSize = 42
    font_weight: Literal["normal", "bold"] = "normal"
    colour: Colour = "#FFFFFF"
    background: Colour | None = None
    x: Percent = 50
    y: Percent = 90
    alignment: Literal["left", "center", "right"] = "center"
    outline: Stroke = 2
    shadow: Stroke = 0
    opacity: Percent = 100
    effect: Literal["none", "highlight", "karaoke"] = "none"
    accent: Colour = "#FFD65C"
    keywords: Keywords = ()


class WordTiming(SchemaV1):
    text: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]
    start_us: Timestamp
    end_us: Duration


def word_spans(text: str, words: tuple[WordTiming, ...]) -> list[tuple[int, int]]:
    spans = []
    cursor = 0
    for word in words:
        start = text.find(word.text, cursor)
        if start < 0:
            raise ValueError("Word timings must match the text in order.")
        cursor = start + len(word.text)
        spans.append((start, cursor))
    return spans


class TimedText(SchemaV1):
    text: TextContent
    start_us: Timestamp
    end_us: Duration
    words: Annotated[tuple[WordTiming, ...], Field(max_length=256)] = ()

    @model_validator(mode="after")
    def validate_timing(self) -> "TimedText":
        if self.end_us <= self.start_us:
            raise ValueError("Text end must be later than its start.")
        if any(
            ord(character) < 32 and character not in "\n\r\t" for character in self.text
        ):
            raise ValueError("Text contains unsupported control characters.")
        previous_start = self.start_us
        for word in self.words:
            if not previous_start <= word.start_us < word.end_us <= self.end_us:
                raise ValueError(
                    "Word timing must be ordered and within its text interval."
                )
            previous_start = word.start_us
        word_spans(self.text, self.words)
        return self


class TextElement(TimedText):
    id: UUID = Field(default_factory=uuid4)
    asset_id: UUID | None = None
    style: TextStyle = Field(default_factory=TextStyle)

    @model_validator(mode="after")
    def validate_effect(self) -> "TextElement":
        if self.style.effect != "none" and not self.words:
            raise ValueError("Timed highlighting requires word timings.")
        return self


class TemplateState(SchemaV1):
    recipe: EditRecipe | None = Field(default=None, exclude_if=lambda v: v is None)
    ramps: tuple[SpeedRamp, ...] = Field(
        default=(), max_length=200, exclude_if=lambda v: not v
    )
    beat_cuts_us: tuple[Timestamp, ...] = Field(
        default=(), max_length=200, exclude_if=lambda v: not v
    )
    key: Name
    width: Literal[720, 1080]
    layout: OutputLayout | None = None
    opening_us: Timestamp = 0
    # Only replace layers owned by the prior template when changing looks.
    layers: tuple[UUID, ...] = ()
    graded: tuple[UUID, ...] = ()


class Timeline(SchemaV1):
    battle_cut: str | None = Field(
        default=None, pattern="^[0-9a-f]{64}$", exclude_if=lambda v: v is None
    )
    battle: Board | None = Field(default=None, exclude_if=lambda v: v is None)
    canvas: Canvas | None = Field(default=None, exclude_if=lambda v: v is None)
    production: TemplateState | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    background: VideoBackground | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    tracks: tuple[Track, ...] = ()
    scenes: tuple[Scene, ...] = Field(
        default=(), max_length=60, exclude_if=lambda value: not value
    )
    brand: Brand | None = Field(default=None, exclude_if=lambda value: value is None)
    storyboard: Storyboard | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    camera: tuple[CameraEffect, ...] = Field(
        default=(), max_length=200, exclude_if=lambda value: not value
    )
    output_aspect_ratio: Aspect | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    visual: VisualSettings | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    audio: AudioMix | None = Field(default=None, exclude_if=lambda value: value is None)
    motion: tuple[MotionElement, ...] = Field(
        default=(), max_length=64, exclude_if=lambda value: not value
    )
    transitions: tuple[Transition, ...] = Field(
        default=(), max_length=20, exclude_if=lambda value: not value
    )
    text: tuple[TextElement, ...] = Field(
        default=(), exclude_if=lambda value: not value
    )

    @model_validator(mode="after")
    def validate_ids(self) -> "Timeline":
        if len({item.id for item in self.scenes}) != len(self.scenes):
            raise ValueError("Scene IDs must be unique.")
        layers = [layer.id for scene in self.scenes for layer in scene.layers]
        if len(set(layers)) != len(layers):
            raise ValueError("Scene layer IDs must be unique across the timeline.")
        for left, right in zip(self.scenes, self.scenes[1:]):
            if left.end_us > right.start_us:
                raise ValueError(
                    "Scenes must be ordered and cannot overlap other scenes."
                )
        track_ids = {track.id for track in self.tracks}
        if len(track_ids) != len(self.tracks):
            raise ValueError("track IDs must be unique")
        clips = [clip for track in self.tracks for clip in track.clips]
        if len({clip.id for clip in clips}) != len(clips):
            raise ValueError("clip IDs must be unique across the timeline")
        if len({element.id for element in self.text}) != len(self.text):
            raise ValueError("Text element IDs must be unique.")
        if len({item.id for item in self.motion}) != len(self.motion):
            raise ValueError("Motion element IDs must be unique.")
        if len({item.id for item in self.transitions}) != len(self.transitions):
            raise ValueError("Transition IDs must be unique.")
        if self.audio and not set(self.audio.detached).issubset(
            {clip.id for clip in clips}
        ):
            raise ValueError(
                "Detached source audio must reference existing picture clips."
            )
        camera_targets = {item.clip_id for item in self.camera}
        if len({item.id for item in self.camera}) != len(self.camera) or len(
            camera_targets
        ) != len(self.camera):
            raise ValueError("Camera IDs must be unique with one effect per clip.")
        if not camera_targets.issubset({clip.id for clip in clips}):
            raise ValueError("Camera effects must reference an existing picture clip.")
        if self.visual:
            targets = {
                item.clip_id
                for item in (
                    *self.visual.grades,
                    *self.visual.effects,
                    *self.visual.masks,
                )
            }
            if not (targets - {None}).issubset({clip.id for clip in clips}):
                raise ValueError("Visual edits must target existing picture clips.")
            layers = {
                "text": {item.id for item in self.text},
                "motion": {item.id for item in self.motion},
            }
            if any(
                item.element_id not in layers[item.kind] for item in self.visual.behind
            ):
                raise ValueError(
                    "Depth assignments must reference an existing graphics element."
                )
        self.transition_windows()
        return self

    def source_cut(self):
        """A clean, editable comparison at matching retained source positions."""
        tracks = self.tracks
        if tracks and self.production and self.production.beat_cuts_us:
            beats = set(self.production.beat_cuts_us)
            merged: list[Clip] = []
            for clip in tracks[0].clips:
                prev = merged[-1] if merged else None
                if (
                    prev
                    and clip.timeline_start_us in beats
                    and prev.asset_id == clip.asset_id
                    and prev.source_end_us == clip.source_start_us
                    and prev.timeline_start_us
                    + prev.source_end_us
                    - prev.source_start_us
                    == clip.timeline_start_us
                ):
                    merged[-1] = prev.model_copy(
                        update={"source_end_us": clip.source_end_us}
                    )
                else:
                    merged.append(clip)
            tracks = (
                tracks[0].model_copy(update={"clips": tuple(merged)}),
                *tracks[1:],
            )
        return Timeline(tracks=tracks, output_aspect_ratio=self.output_aspect_ratio)

    def transition_windows(self) -> dict[UUID, tuple[int, int, int]]:
        candidates = {}
        for track in self.tracks:
            clips = sorted(track.clips, key=lambda clip: clip.timeline_start_us)
            for left, right in zip(clips, clips[1:]):
                end = left.timeline_start_us + left.source_end_us - left.source_start_us
                if end == right.timeline_start_us:
                    candidates[left.id, right.id] = track.id, left, right
        windows = {}
        by_track = {}
        for transition in self.transitions:
            pair = candidates.get((transition.from_clip_id, transition.to_clip_id))
            if pair is None:
                raise ValueError(
                    "Transitions require two adjacent, touching clips on the same track."
                )
            track_id, left, right = pair
            boundary = right.timeline_start_us
            start = boundary - transition.duration_us // 2
            end = start + transition.duration_us
            if (
                start < left.timeline_start_us
                or end > boundary + right.source_end_us - right.source_start_us
            ):
                raise ValueError(
                    "The transition duration must fit on both sides of the cut."
                )
            by_track.setdefault(track_id, []).append((start, end))
            windows[transition.id] = (start, boundary, end)
        for intervals in by_track.values():
            intervals.sort()
            if any(left[1] > right[0] for left, right in zip(intervals, intervals[1:])):
                raise ValueError("Transitions on the same track cannot overlap.")
        return windows


class ProjectSummary(SchemaV1):
    id: UUID = Field(default_factory=uuid4)
    name: Name
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @model_validator(mode="after")
    def validate_dates(self) -> "ProjectSummary":
        if self.updated_at < self.created_at:
            raise ValueError("updated_at cannot precede created_at")
        return self


class Project(ProjectSummary):
    settings: ProjectSettings = Field(default_factory=ProjectSettings)
    assets: tuple[MediaAsset, ...] = ()
    timeline: Timeline = Field(default_factory=Timeline)

    @model_validator(mode="after")
    def validate_asset_references(self) -> "Project":
        assets = {asset.id: asset for asset in self.assets}
        if len(assets) != len(self.assets):
            raise ValueError("asset IDs must be unique")

        def require(asset_id, kinds):
            asset = assets.get(asset_id)
            if asset is None or asset.kind not in kinds:
                raise ValueError(
                    "A scene references a missing or incompatible project asset."
                )
            return asset

        if board := self.timeline.battle:
            d = board.direction
            for ref in (d.left.reference_id, d.right.reference_id, d.reference_id):
                if ref:
                    require(ref, {"image"})
            for beat in board.scenes:
                if beat.source_id:
                    require(beat.source_id, {"image", "video"})
            for key in (board.music_id, board.impact_id):
                if key:
                    asset = require(key, {"audio", "video"})
                    if (
                        not asset.has_audio
                        or not asset.duration_us
                        or asset.duration_us < 50000
                    ):
                        raise ValueError("Choose an audio track at least 50 ms long.")
        production = self.timeline.production
        if production and production.layout:
            layout = production.layout
            if layout.facecam_id:
                require(layout.facecam_id, {"video"})
            if layout.showcase:
                for item in (layout.showcase.artwork_id, layout.showcase.avatar_id):
                    if item:
                        require(item, {"image"})
        background = self.timeline.background
        if background:
            if background.mode == "still":
                media = require(background.asset_id, {"video"})
                if not media.duration_us or background.still_us >= media.duration_us:
                    raise ValueError("Choose a still inside the source video.")
            elif background.mode in {"image", "video"}:
                media = require(background.asset_id, {background.mode})
                if not media.resolution or (
                    media.kind == "video" and not media.duration_us
                ):
                    raise ValueError(
                        "Choose background media with known dimensions and duration."
                    )
            elif background.asset_id is not None:
                raise ValueError(
                    "Only image and custom video backgrounds use a separate asset."
                )
        brands = [self.timeline.brand, *(scene.brand for scene in self.timeline.scenes)]
        board = self.timeline.storyboard
        if board:
            for shot in board.scenes:
                brands.append(shot.options.brand)
                for asset_id in shot.options.assets:
                    require(asset_id, {"image", "video"})
                if shot.audio_asset_id:
                    require(shot.audio_asset_id, {"audio"})
        for brand in brands:
            if brand and brand.logo_asset_id:
                require(brand.logo_asset_id, {"image"})
        for scene in self.timeline.scenes:
            for layer in scene.layers:
                if layer.motion and layer.motion.properties.image_asset_id:
                    require(layer.motion.properties.image_asset_id, {"image"})
                if layer.asset_id:
                    allowed = {
                        "image": {"image"},
                        "video": {"video"},
                        "audio": {"audio"},
                    }
                    asset = require(
                        layer.asset_id, allowed.get(layer.kind, {"video", "image"})
                    )
                    if asset.kind == "image":
                        if layer.source_start_us or layer.source_end_us:
                            raise ValueError("A still image has no source time range.")
                    elif (
                        not asset.duration_us
                        or layer.source_start_us >= asset.duration_us
                        or (
                            layer.source_end_us is not None
                            and layer.source_end_us > asset.duration_us
                        )
                    ):
                        raise ValueError(
                            "A scene source range exceeds the media duration."
                        )
        for track in self.timeline.tracks:
            for clip in track.clips:
                asset = assets.get(clip.asset_id)
                if asset is None:
                    raise ValueError(
                        f"clip references an unknown asset: {clip.asset_id}"
                    )
                if (
                    asset.duration_us is not None
                    and clip.source_end_us > asset.duration_us
                ):
                    raise ValueError("clip source range exceeds the asset duration")
                if asset.kind == "image" and clip.source_start_us != 0:
                    raise ValueError("still image clips must start at source time zero")
        clips = {
            clip.id: clip for track in self.timeline.tracks for clip in track.clips
        }
        for effect in self.timeline.camera:
            asset = assets[clips[effect.clip_id].asset_id]
            if (
                asset.kind != "video"
                or asset.duration_us is None
                or effect.end_us > asset.duration_us
            ):
                raise ValueError("Camera effects must fit the video source.")
        if self.timeline.visual:
            visual = self.timeline.visual
            for effect in (*visual.grades, *visual.effects, *visual.masks):
                if effect.clip_id is None:
                    continue
                asset = assets[clips[effect.clip_id].asset_id]
                if asset.kind != "video" or asset.duration_us is None:
                    raise ValueError("Visual edits require video sources.")
            for effect in visual.effects:
                if effect.end_us > assets[clips[effect.clip_id].asset_id].duration_us:
                    raise ValueError("Visual effect times must fit the source media.")
            for mask in visual.masks:
                if mask.background_asset_id:
                    image = assets.get(mask.background_asset_id)
                    if image is None or image.kind != "image":
                        raise ValueError(
                            "A replacement image must be an imported still."
                        )
        if self.timeline.audio:
            for track in self.timeline.audio.tracks:
                for clip in track.clips:
                    if clip.sound:
                        maximum = SOUND_LENGTHS[clip.sound]
                    else:
                        asset = assets.get(clip.asset_id)
                        if (
                            asset is None
                            or not asset.has_audio
                            or asset.duration_us is None
                        ):
                            raise ValueError(
                                "An audio clip requires a source with known audio duration."
                            )
                        maximum = asset.duration_us
                    if clip.source_end_us > maximum:
                        raise ValueError("The audio source range exceeds its duration.")
        for element in self.timeline.text:
            if element.asset_id is not None:
                asset = assets.get(element.asset_id)
                if (
                    asset is None
                    or asset.duration_us is None
                    or element.end_us > asset.duration_us
                ):
                    raise ValueError(
                        "Source-linked captions must fit an imported media asset."
                    )
        for motion in self.timeline.motion:
            asset_id = motion.properties.image_asset_id
            if asset_id is not None and (
                asset_id not in assets or assets[asset_id].kind != "image"
            ):
                raise ValueError(
                    "A motion image overlay requires an imported image asset."
                )
        return self

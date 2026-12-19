from collections.abc import Iterable
from typing import Annotated, Literal, get_args
from uuid import UUID, uuid4

from pydantic import Field

from .camera import output_resolution
from .cut import clip_end
from .errors import InvalidEdit
from .models import Project, Timeline
from .motion import make_preset
from .motion_models import Keyframe, MotionProperties, Transform
from .scene_models import (
    Background,
    BoardScene,
    Brand,
    Label,
    Layer,
    Scene,
    SceneSkill,
    SceneTransition,
    Storyboard,
    Template,
    TemplateOptions,
)
from .schema import SchemaV1, Timestamp

TEMPLATES = get_args(Template)
SKILLS = get_args(SceneSkill)


class PutScene(SchemaV1):
    operation: Literal["create", "edit"]
    scene: Scene


class SceneTarget(SchemaV1):
    operation: Literal["delete", "duplicate", "split", "resize", "move"]
    scene_id: UUID
    time_us: Timestamp | None = None


class Reorder(SchemaV1):
    operation: Literal["reorder"]
    scene_ids: Annotated[tuple[UUID, ...], Field(max_length=60)]


class PutLayer(SchemaV1):
    operation: Literal["add_layer", "edit_layer"]
    scene_id: UUID
    layer: Layer


class LayerTarget(SchemaV1):
    operation: Literal["delete_layer", "order_layer"]
    scene_id: UUID
    layer_id: UUID
    index: Annotated[int, Field(strict=True, ge=0, le=31)] | None = None


class LayerLayout(SchemaV1):
    operation: Literal["group", "align", "distribute"]
    scene_id: UUID
    layer_ids: Annotated[tuple[UUID, ...], Field(min_length=1, max_length=32)]
    group: Label | None = None
    axis: Literal["x", "y"] = "x"
    alignment: Literal["min", "center", "max"] = "center"


class ApplyTemplate(SchemaV1):
    operation: Literal["template"]
    template: Template
    options: TemplateOptions
    start_us: Timestamp | None = None


class SetBrand(SchemaV1):
    operation: Literal["brand"]
    brand: Brand | None


class SetBoard(SchemaV1):
    operation: Literal["storyboard"]
    storyboard: Storyboard | None


class Assemble(SchemaV1):
    operation: Literal["assemble"]
    storyboard: Storyboard


class BuildBoard(SchemaV1):
    operation: Literal["build_storyboard"]
    replace: bool = False


class ApplySkill(SchemaV1):
    operation: Literal["skill"]
    skill: SceneSkill
    options: TemplateOptions


SceneEdit = Annotated[
    PutScene
    | SceneTarget
    | Reorder
    | PutLayer
    | LayerTarget
    | LayerLayout
    | ApplyTemplate
    | SetBrand
    | Assemble
    | SetBoard
    | BuildBoard
    | ApplySkill,
    Field(discriminator="operation"),
]


def timeline_end(timeline: Timeline) -> int:
    audio = timeline.audio
    return max(
        [
            0,
            *(scene.end_us for scene in timeline.scenes),
            *(clip_end(clip) for track in timeline.tracks for clip in track.clips),
            *(
                clip.end
                for track in (audio.tracks if audio else ())
                for clip in track.clips
            ),
            *(item.end_us for item in timeline.motion),
            *(item.end_us for item in timeline.text if item.asset_id is None),
        ]
    )


def _copy(model, **values):
    return type(model).model_validate({**dict(model), **values})


def _target(items, target):
    for index, item in enumerate(items):
        if item.id == target:
            return index
    raise InvalidEdit("The selected scene or layer does not exist.")


def _arrange(layers: list[Layer], command: LayerLayout) -> None:
    indices = [_target(layers, target) for target in command.layer_ids]
    if len(set(indices)) != len(indices):
        raise InvalidEdit("Select each layer only once.")
    if command.operation == "group":
        for index in indices:
            layers[index] = _copy(layers[index], group=command.group)
        return
    axis = command.axis

    def position(index):
        return getattr(layers[index].transform, axis)

    if command.operation == "distribute":
        if len(indices) < 3:
            raise InvalidEdit("Select at least three layers to distribute.")
        indices.sort(key=position)
        first, last = position(indices[0]), position(indices[-1])
        values = [
            first + (last - first) * i / (len(indices) - 1) for i in range(len(indices))
        ]
    else:
        coordinates = [position(index) for index in indices]
        low, high = min(coordinates), max(coordinates)
        value = {"min": low, "max": high, "center": (low + high) / 2}[command.alignment]
        values = [value] * len(indices)
    for index, value in zip(indices, values, strict=True):
        layers[index] = _copy(
            layers[index], transform=_copy(layers[index].transform, **{axis: value})
        )


def make_scene(
    project: Project, template: Template, options: TemplateOptions, start: int
) -> Scene:
    duration = options.duration_us
    brand = options.brand or project.timeline.brand or Brand()
    size = output_resolution(
        project.settings.resolution, project.timeline.output_aspect_ratio
    )
    width, height = min(3840, max(64, size.width)), min(3840, max(64, size.height))
    title = options.title.strip()
    subtitle = options.subtitle.strip()
    title_limit = 44 if width < height else 60
    # Brand fallbacks stay live when the layer has no override.
    motion_style = MotionProperties(
        font_family=brand.font_family,
        font_size=title_limit,
        colour=brand.text,
        accent=brand.accent,
    )
    animation = ()
    if options.intensity:
        end = min(duration, round(180_000 + 650_000 * options.intensity))
        animation = (
            Keyframe(property="opacity", offset_us=0, value=0),
            Keyframe(property="opacity", offset_us=end, value=1, easing="ease_out"),
        )

    def label(name, text, y, size, **transform):
        return Layer(
            name=name,
            kind="text",
            text=text,
            font_size=size,
            transform=Transform(y=y, **transform),
            keyframes=animation,
        )

    vivid = {
        "product-reveal",
        "testimonial",
        "pricing-introduction",
        "call-to-action",
        "outro",
    }
    background = Background(
        brand_gradient="primary" if template in vivid else "secondary"
    )
    media = options.assets or (
        (brand.logo_asset_id,)
        if template == "logo-reveal" and brand.logo_asset_id
        else ()
    )
    assets = {asset.id: asset for asset in project.assets}
    if any(
        asset_id not in assets or assets[asset_id].kind not in {"image", "video"}
        for asset_id in media
    ):
        raise InvalidEdit(
            "Choose an imported image, video or browser capture for this template."
        )
    if template in {
        "browser-walkthrough",
        "device-showcase",
        "before-and-after",
    } and len(media) < (2 if template == "before-and-after" else 1):
        raise InvalidEdit("This template requires project assets for each screen.")
    layers = []
    focus = ()
    if options.intensity and template in {
        "browser-walkthrough",
        "device-showcase",
        "product-reveal",
    }:
        focus = (
            Keyframe(
                property="scale",
                offset_us=duration,
                value=1 + 0.09 * options.intensity,
                easing="ease_in_out",
            ),
        )
    for index, asset_id in enumerate(media):
        kind = (
            "device"
            if template in {"browser-walkthrough", "device-showcase"}
            else assets[asset_id].kind
        )
        layers.append(
            Layer(
                name=f"Screen {index + 1}",
                kind=kind,
                asset_id=asset_id,
                device="laptop" if template == "device-showcase" else "browser",
                transform=Transform(
                    x=(27 if index == 0 else 73) if len(media) > 1 else 50,
                    y=61,
                    width=43 if len(media) > 1 else 76,
                    height=54,
                ),
                keyframes=(*animation, *focus),
            )
        )
    layouts = {
        "hero-introduction": (43, 63, 74),
        "product-reveal": (37, 52, 74),
        "feature-highlight": (33, 50, 68),
        "browser-walkthrough": (21, 30, 93),
        "before-and-after": (20, 31, 92),
        "testimonial": (42, 62, 75),
        "statistics-showcase": (24, 72, 84),
        "pricing-introduction": (29, 51, 67),
        "device-showcase": (18, 30, 92),
        "call-to-action": (39, 56, 71),
        "logo-reveal": (36, 61, 76),
        "outro": (42, 59, 73),
    }
    headline_y, subtitle_y, detail_y = (17, 29, 94) if media else layouts[template]
    if template == "before-and-after":
        layers.extend(
            (
                label("Before label", "Before", 88, 24, x=27, width=38, height=8),
                label("After label", "After", 88, 24, x=73, width=38, height=8),
            )
        )
    if not media and template in {
        "testimonial",
        "pricing-introduction",
        "feature-highlight",
    }:
        layers.append(
            Layer(
                name="Panel",
                kind="shape",
                brand_colour="secondary",
                radius=24,
                transform=Transform(y=50, width=82, height=69),
                keyframes=animation,
            )
        )
    if not media and template == "call-to-action" and options.detail:
        layers.append(
            Layer(
                name="Action background",
                kind="shape",
                brand_colour="secondary",
                transform=Transform(y=detail_y, width=44, height=12),
                keyframes=animation,
            )
        )
    if title:
        layers.append(
            label("Headline", title, headline_y, title_limit, width=88, height=25)
        )
    if subtitle:
        layers.append(label("Subtitle", subtitle, subtitle_y, 27, width=84, height=13))
    if options.detail and template != "statistics-showcase":
        layers.append(
            label("Detail", options.detail, detail_y, 21, width=84, height=10)
        )
    if not media and template == "statistics-showcase":
        try:
            statistic = float(options.detail or "0")
        except ValueError as error:
            raise InvalidEdit("Enter a numeric statistic for this template.") from error
        if not -1_000_000 <= statistic <= 1_000_000:
            raise InvalidEdit("Enter a statistic from -1,000,000 through 1,000,000.")
        counter = make_preset(
            "animated_statistic",
            0,
            duration,
            properties=_copy(motion_style, to_value=statistic),
        )
        layers.append(
            Layer(
                name="Statistic",
                kind="motion",
                motion=counter,
                transform=Transform(y=49, width=76, height=28),
            )
        )
    elif not media:
        layers.insert(
            0,
            Layer(
                name="Accent",
                kind="shape",
                brand_colour="accent",
                transform=Transform(y=headline_y - 13, width=11, height=1.2),
                keyframes=animation,
            ),
        )
    return Scene(
        name=template.replace("-", " ").title(),
        start_us=start,
        duration_us=duration,
        width=width,
        height=height,
        layers=tuple(layers),
        brand=options.brand,
        background=background,
    )


def default_board(
    skill: SceneSkill, options: TemplateOptions, aspect="16:9"
) -> Storyboard:
    stages = {
        "website-showcase": (
            "hero-introduction",
            "browser-walkthrough",
            "call-to-action",
        ),
        "saas-product-launch": (
            "hero-introduction",
            "product-reveal",
            "feature-highlight",
            "call-to-action",
        ),
        "animated-explainer": ("hero-introduction", "feature-highlight", "outro"),
    }[skill]
    if skill == "website-showcase" and not options.assets:
        raise InvalidEdit(
            "Capture or import a screen before applying Website Showcase."
        )
    scenes = []
    for index, template in enumerate(stages):
        final = index == len(stages) - 1
        media = options.assets if 0 < index < len(stages) - 1 else ()
        description = template.replace("-", " ").capitalize()
        headline = (
            options.title if index == 0 or final else options.subtitle or description
        )
        scenes.append(
            BoardScene(
                template=template,
                description=description,
                options=_copy(
                    options,
                    assets=media,
                    title=headline,
                    subtitle=options.subtitle if index == 0 else "",
                    detail=options.detail if final else "",
                ),
                transition=SceneTransition(
                    duration_us=min(350_000, options.duration_us)
                )
                if index
                else None,
            )
        )
    return Storyboard(
        objective=options.title,
        target_duration_us=len(stages) * options.duration_us,
        aspect_ratio=aspect,
        scenes=tuple(scenes),
    )


def _build(project: Project, board: Storyboard, start: int) -> Iterable[Scene]:
    for shot in board.scenes:
        if shot.required_assets and len(shot.options.assets) < len(
            shot.required_assets
        ):
            raise InvalidEdit(f"Assign the required screen assets for {shot.template}.")
        scene = make_scene(project, shot.template, shot.options, start)
        if shot.tool == "FFmpeg":
            if shot.options.assets or shot.transition:
                raise InvalidEdit(
                    "Use Remotion for layered media or scene transitions."
                )
            scene = _copy(
                scene,
                layers=tuple(layer for layer in scene.layers if layer.kind == "text"),
                background=Background(colour="#000000"),
                title_animation=(
                    "slide"
                    if shot.options.intensity > 0.7
                    else "fade"
                    if shot.options.intensity
                    else "none"
                ),
            )
        if shot.audio_asset_id:
            scene = _copy(
                scene,
                layers=(
                    *scene.layers,
                    Layer(
                        kind="audio",
                        name="Narration",
                        asset_id=shot.audio_asset_id,
                        audio_role="voiceover",
                    ),
                ),
            )
        yield _copy(scene, transition=shot.transition)
        start += scene.duration_us


def edit_scenes(
    project: Project, command: SceneEdit | tuple[SceneEdit, ...]
) -> Timeline:
    if isinstance(command, tuple):
        for item in command:
            project = project.model_copy(
                update={"timeline": edit_scenes(project, item)}
            )
        return project.timeline
    timeline = project.timeline
    scenes = list(timeline.scenes)
    if isinstance(command, SetBrand):
        return _copy(timeline, brand=command.brand)
    if isinstance(command, Assemble):
        # The caller holds a revision. Preserve unrelated scene/layer IDs and
        # retime only the starts displaced by a changed duration.
        old = timeline.storyboard
        if scenes and (not old or len(scenes) != len(old.scenes)):
            raise InvalidEdit("The scene list changed. Continue in the timeline.")
        board = command.storyboard
        base = _copy(
            timeline,
            storyboard=board,
            output_aspect_ratio=board.aspect_ratio,
            scenes=(),
        )
        view = project.model_copy(update={"timeline": base})
        rebuilt = []
        for i, scene in enumerate(_build(view, board, 0)):
            if (
                old
                and i < len(scenes)
                and old.aspect_ratio == board.aspect_ratio
                and old.scenes[i] == board.scenes[i]
            ):
                scene = _copy(scenes[i], start_us=scene.start_us)
            rebuilt.append(scene)
        return _copy(base, scenes=tuple(rebuilt))
    if isinstance(command, SetBoard):
        return _copy(timeline, storyboard=command.storyboard)
    if isinstance(command, (BuildBoard, ApplySkill)):
        board = (
            default_board(
                command.skill, command.options, timeline.output_aspect_ratio or "16:9"
            )
            if isinstance(command, ApplySkill)
            else timeline.storyboard
        )
        if board is None:
            raise InvalidEdit("Create a storyboard before constructing scenes.")
        if isinstance(command, BuildBoard) and command.replace:
            scenes.clear()
            timeline = _copy(timeline, scenes=())
        timeline = _copy(
            timeline, storyboard=board, output_aspect_ratio=board.aspect_ratio
        )
        project = project.model_copy(update={"timeline": timeline})
        scenes.extend(_build(project, board, timeline_end(timeline)))
    elif isinstance(command, ApplyTemplate):
        start = timeline_end(timeline) if command.start_us is None else command.start_us
        scenes.append(make_scene(project, command.template, command.options, start))
    elif isinstance(command, PutScene):
        if command.operation == "create":
            scenes.append(command.scene)
        else:
            scenes[_target(scenes, command.scene.id)] = command.scene
    elif isinstance(command, Reorder):
        ids = {scene.id: scene for scene in scenes}
        if len(command.scene_ids) != len(ids) or set(command.scene_ids) != set(ids):
            raise InvalidEdit("Reordering requires every scene ID exactly once.")
        start = scenes[0].start_us if scenes else 0
        scenes = []
        for scene_id in command.scene_ids:
            scene = _copy(ids[scene_id], start_us=start)
            scenes.append(scene)
            start = scene.end_us
    else:
        index = _target(scenes, command.scene_id)
        scene = scenes[index]
        if isinstance(command, SceneTarget):
            value = command.time_us
            if command.operation == "delete":
                del scenes[index]
            elif command.operation == "duplicate":
                scenes.append(
                    _copy(
                        scene,
                        id=uuid4(),
                        start_us=timeline_end(timeline),
                        layers=tuple(
                            _copy(layer, id=uuid4()) for layer in scene.layers
                        ),
                    )
                )
            elif value is None:
                raise InvalidEdit("Enter a time for this scene edit.")
            elif command.operation == "move":
                scenes[index] = _copy(scene, start_us=value)
            elif command.operation == "resize":
                scenes[index] = _copy(
                    scene,
                    duration_us=value,
                    content_duration_us=max(
                        scene.content_duration_us or scene.duration_us,
                        scene.content_offset_us + value,
                    ),
                    transition=_bounded_transition(scene, value),
                )
            else:
                if not 0 < value < scene.duration_us:
                    raise InvalidEdit(
                        "Split inside the scene using a scene-relative time."
                    )
                extent = scene.content_duration_us or scene.duration_us
                scenes[index] = _copy(
                    scene,
                    duration_us=value,
                    content_duration_us=extent,
                    transition=_bounded_transition(scene, value),
                )
                scenes.append(
                    _copy(
                        scene,
                        id=uuid4(),
                        start_us=scene.start_us + value,
                        duration_us=scene.duration_us - value,
                        content_duration_us=extent,
                        content_offset_us=scene.content_offset_us + value,
                        transition=None,
                        layers=tuple(
                            _copy(layer, id=uuid4()) for layer in scene.layers
                        ),
                    )
                )
        else:
            layers = list(scene.layers)
            if isinstance(command, PutLayer):
                if command.operation == "add_layer":
                    layers.append(command.layer)
                else:
                    layers[_target(layers, command.layer.id)] = command.layer
            elif isinstance(command, LayerTarget):
                layer = layers.pop(_target(layers, command.layer_id))
                if command.operation == "order_layer":
                    if command.index is None or command.index > len(layers):
                        raise InvalidEdit("Choose a layer index within this scene.")
                    layers.insert(command.index, layer)
            else:
                _arrange(layers, command)
            scenes[index] = _copy(scene, layers=tuple(layers))
    return _copy(
        timeline, scenes=tuple(sorted(scenes, key=lambda scene: scene.start_us))
    )


def _bounded_transition(scene: Scene, duration: int) -> SceneTransition | None:
    return (
        _copy(scene.transition, duration_us=min(duration, scene.transition.duration_us))
        if scene.transition and duration
        else None
    )

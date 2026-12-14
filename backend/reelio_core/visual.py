import math
from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID

from .errors import InvalidEdit
from .visual_models import ColorControls, ColorPreset, VisualPreset, VisualSettings

COLOR_PRESETS: dict[ColorPreset, dict[str, float]] = {
    "natural": {"contrast": 0.08, "saturation": 0.06, "shadows": 0.08},
    "cinematic": {
        "contrast": 0.27,
        "saturation": -0.12,
        "highlights": -0.20,
        "shadows": 0.10,
    },
    "teal-and-orange": {
        "temperature": 0.24,
        "saturation": 0.14,
        "contrast": 0.18,
        "red": 0.14,
        "blue": 0.12,
    },
    "warm-film": {
        "temperature": 0.33,
        "shadows": 0.21,
        "highlights": -0.22,
        "saturation": -0.10,
    },
    "cool-documentary": {
        "temperature": -0.23,
        "shadows": 0.15,
        "contrast": 0.10,
        "saturation": -0.14,
    },
    "vintage": {
        "temperature": 0.30,
        "contrast": -0.32,
        "black": -0.22,
        "saturation": -0.35,
    },
    "high-contrast": {"contrast": 0.57, "shadows": -0.16, "highlights": 0.10},
    "soft-portrait": {
        "contrast": -0.20,
        "highlights": -0.24,
        "shadows": 0.19,
        "temperature": 0.10,
    },
    "monochrome": {"saturation": -1, "contrast": 0.22},
    "silver-print": {
        "saturation": -0.68,
        "contrast": 0.24,
        "highlights": -0.30,
        "shadows": 0.12,
        "temperature": -0.17,
    },
    "clean-product": {
        "contrast": 0.12,
        "saturation": 0.12,
        "sharpening": 0.17,
        "white": 0.12,
    },
}
VISUAL_PRESETS: dict[VisualPreset, tuple[ColorPreset | None, tuple[str, ...]]] = {
    "cinematic-portrait": ("cinematic", ("vignette", "diffusion")),
    "clean-product": ("clean-product", ()),
    "film-look": ("warm-film", ("film-grain", "vignette", "glow")),
    "soft-documentary": ("cool-documentary", ("diffusion",)),
    "premium-talking-head": ("soft-portrait", ("vignette",)),
    "background-blur": (None, ("background-blur",)),
    "behind-subject-typography": (None, ()),
}
MAX_LUT_BYTES = 3 * 1024 * 1024


def color_preset(name: ColorPreset, intensity: float) -> ColorControls:
    return ColorControls(
        **{field: value * intensity for field, value in COLOR_PRESETS[name].items()}
    )


@dataclass(frozen=True)
class Cube:
    size: int
    values: tuple[tuple[float, float, float], ...]
    low: tuple[float, float, float] = (0.0, 0.0, 0.0)
    high: tuple[float, float, float] = (1.0, 1.0, 1.0)

    def serialize(self, intensity: float = 1) -> bytes:
        # .cube files enumerate red fastest, then green and blue.
        axes = f"DOMAIN_MIN {' '.join(map(str, self.low))}\nDOMAIN_MAX {' '.join(map(str, self.high))}"
        lines = [f"LUT_3D_SIZE {self.size}", axes]
        for index, values in enumerate(self.values):
            positions = (
                index % self.size,
                index // self.size % self.size,
                index // self.size**2,
            )
            original = (
                low + (high - low) * position / (self.size - 1)
                for low, high, position in zip(
                    self.low, self.high, positions, strict=True
                )
            )
            lines.append(
                " ".join(
                    f"{(1 - intensity) * a + intensity * b:.8g}"
                    for a, b in zip(original, values, strict=True)
                )
            )
        return ("\n".join(lines) + "\n").encode("ascii")

    @property
    def digest(self) -> str:
        return sha256(self.serialize()).hexdigest()


def parse_cube(raw: bytes) -> Cube:
    if not raw or len(raw) > MAX_LUT_BYTES:
        raise InvalidEdit("A .cube file must be nonempty and at most 3 MiB.")
    size = 0
    low, high = (0.0,) * 3, (1.0,) * 3
    values = []
    defined = set()
    try:
        for line in raw.decode("utf-8-sig").splitlines():
            tokens = line.partition("#")[0].split()
            if not tokens:
                continue
            name = tokens[0]
            if name == "TITLE":
                continue
            if name in {"LUT_3D_SIZE", "DOMAIN_MIN", "DOMAIN_MAX"}:
                if values or name in defined:
                    raise ValueError
                defined.add(name)
                if name == "LUT_3D_SIZE":
                    if len(tokens) != 2 or not 2 <= (size := int(tokens[1])) <= 33:
                        raise ValueError
                    continue
                bounds = tuple(map(float, tokens[1:]))
                if len(bounds) != 3 or not all(0 <= x <= 1 for x in bounds):
                    raise ValueError
                if name == "DOMAIN_MIN":
                    low = bounds
                else:
                    high = bounds
                continue
            sample = tuple(map(float, tokens))
            if (
                not size
                or len(values) >= size**3
                or len(sample) != 3
                or not all(math.isfinite(x) and 0 <= x <= 1 for x in sample)
            ):
                raise ValueError
            values.append(sample)
        if (
            not size
            or len(values) != size**3
            or any(a >= b for a, b in zip(low, high, strict=True))
        ):
            raise ValueError
    except (ValueError, UnicodeError) as error:
        raise InvalidEdit(
            "Use a valid 2–33 point 3D .cube LUT with finite values in [0, 1]."
        ) from error
    return Cube(size, tuple(values), low, high)


def retain_visual(timeline, clips, text=None, motion=None) -> VisualSettings | None:
    visual = timeline.visual
    if not visual:
        return None
    clip_ids = {clip.id for clip in clips}
    elements = {
        "text": {item.id for item in (timeline.text if text is None else text)},
        "motion": {item.id for item in (timeline.motion if motion is None else motion)},
    }
    masks = tuple(item for item in visual.masks if item.clip_id in clip_ids)
    return VisualSettings(
        grades=tuple(
            item
            for item in visual.grades
            if item.clip_id is None or item.clip_id in clip_ids
        ),
        effects=tuple(item for item in visual.effects if item.clip_id in clip_ids),
        masks=masks,
        behind=tuple(
            item
            for item in visual.behind
            if masks and item.element_id in elements[item.kind]
        ),
    )


def copy_clip_visual(
    visual: VisualSettings | None, original: UUID, copies: tuple[UUID, ...]
):
    if not visual:
        return visual
    from uuid import uuid4

    return VisualSettings(
        grades=visual.grades
        + tuple(
            item.model_copy(update={"clip_id": clip_id})
            for clip_id in copies
            for item in visual.grades
            if item.clip_id == original
        ),
        effects=visual.effects
        + tuple(
            item.model_copy(update={"clip_id": clip_id, "id": uuid4()})
            for clip_id in copies
            for item in visual.effects
            if item.clip_id == original
        ),
        masks=visual.masks
        + tuple(
            item.model_copy(update={"clip_id": clip_id})
            for clip_id in copies
            for item in visual.masks
            if item.clip_id == original
        ),
        behind=visual.behind,
    )

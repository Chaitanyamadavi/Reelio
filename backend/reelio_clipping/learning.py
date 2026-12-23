"""Extract portable techniques. No frames, audio, paths, words or cut lists leave analysis."""

import os
from statistics import median
from threading import Event
from typing import Literal

import numpy as np
from pydantic import Field, model_validator

from reelio_core.errors import EditConflict, InvalidEdit
from reelio_core.recipe import CaptionLook, EditRecipe
from reelio_core.resources import heavy_work
from reelio_core.schema import SchemaV1
from reelio_director.models import ReferenceRequest
from reelio_director.reference import analyze_reference, profile_from_metrics
from reelio_render.control import RenderControl, render_control
from reelio_render.errors import RenderFailed

Category = Literal["Custom", "Anime", "Cinematic", "Podcast", "Gaming", "Product"]
Technique = Literal[
    "Rhythm",
    "Transitions",
    "Camera",
    "Speed",
    "Captions",
    "Grade",
    "Background",
    "Effects",
    "Audio",
]


class TechniqueTemplate(SchemaV1):
    name: str = Field(min_length=1, max_length=80, pattern=r"^[^\x00-\x1f]+$")
    category: Category = "Custom"
    recipe: EditRecipe

    @model_validator(mode="after")
    def portable(self):
        if self.recipe.music_id or self.recipe.origin:
            raise ValueError(
                "Portable templates cannot include project assets or local library links."
            )
        if not self.name.strip():
            raise ValueError("Give the template a name.")
        return self


class Observation(SchemaV1):
    technique: Technique
    confidence: float = Field(ge=0, le=1)
    finding: str
    limitation: str


class Learned(SchemaV1):
    template: TechniqueTemplate
    sampled_us: int
    frames: int
    observations: tuple[Observation, ...]


class PictureEvidence:
    """Reduce the Director's existing RGB stream to scalar temporal and spatial cues."""

    def __init__(self):
        self.levels = []
        self.deltas = []
        self.captions = []
        self.bands = []
        self.seams = []
        self.corners = []
        self.previous = None
        self.fixed_edges = None

    def __call__(self, raw, w, h):
        rgb = np.frombuffer(raw, np.uint8).reshape(h, w, 3)
        y = rgb.astype(np.float32) @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
        self.levels.append(float(y.mean()))
        if self.previous is not None:
            self.deltas.append(float(np.abs(y - self.previous).mean()))
        self.previous = y
        # Count persistent corner marks and compare detail in the middle and margins.
        edge = np.abs(np.diff(y, axis=1, prepend=y[:, :1]))
        k = h // 4
        corner_marks = np.concatenate([edge[:k], edge[-k:]]) > 60
        corner_marks[:, w // 4 : -w // 4] = False
        if self.fixed_edges is None:
            self.fixed_edges = corner_marks.astype(np.uint16)
        else:
            self.fixed_edges += corner_marks
        center = edge[k:-k].mean()
        ends = np.concatenate([edge[:k], edge[-k:]])
        outer = np.concatenate([y[:k], y[-k:]])
        self.bands.append(
            (
                float(center),
                float(ends.mean()),
                float(outer.mean()),
                float(outer.std()),
                float((ends**2).mean() / max(0.01, ends.mean())),
            )
        )
        self.seams.append(np.abs(np.diff(y, axis=0)).mean(axis=1))
        corners = np.concatenate(
            [y[:k, : w // 5], y[:k, -(w // 5) :], y[-k:, : w // 5], y[-k:, -(w // 5) :]]
        )
        self.corners.append(float(y[k:-k, w // 4 : -w // 4].mean() - corners.mean()))
        # Short, high-contrast glyph runs on a shared baseline. Never decode text.
        bright = (rgb[:, :, 0] > 165) & (rgb[:, :, 1] > 145) & (y > 160)
        dark = y < 105
        strokes = bright & (np.roll(dark, 2, axis=1) | np.roll(dark, -2, axis=1))
        strokes[:, : w // 10] = False
        strokes[:, -(w // 10) :] = False
        rows = (np.diff(strokes.astype(np.int8), axis=1) > 0).sum(axis=1)
        valid = np.flatnonzero(rows >= 5)
        if not valid.size:
            return
        runs = np.split(valid, np.where(np.diff(valid) > 2)[0] + 1)
        runs = [
            r
            for r in runs
            if 2 <= r[-1] - r[0] + 1 <= h * 0.18 and 0.09 * h <= r.mean() <= 0.91 * h
        ]
        if not runs:
            return
        band = max(runs, key=lambda r: rows[r].sum())
        pixels = rgb[band][strokes[band]]
        self.captions.append(
            (
                len(self.levels),
                float(band.mean() / h),
                float((band[-1] - band[0] + 1) / h),
                float(pixels[:, 2].mean()),
                float(rows[band].sum()),
                float(np.nonzero(strokes[band])[1].mean() / w),
            )
        )

    def caption(self):
        if len(self.captions) < 2:
            return None, "template", 0
        samples = np.array(self.captions)
        # Require a stable baseline over successive frames. Prefer lower thirds
        # over fixed headers when there are multiple plausible text regions.
        delta = np.diff(samples, axis=0)
        stable = (delta[:, 0] == 1) & (abs(delta[:, 1]) < 0.018)
        anchors = samples[1:][stable]
        if len(anchors) < 2:
            return None, "template", 0

        def score(y):
            support = np.count_nonzero(abs(anchors[:, 1] - y) < 0.024)
            return support * (1.4 if 0.55 < y < 0.86 else 1)

        center = max(anchors[:, 1], key=score)
        rows = samples[abs(samples[:, 1] - center) < 0.024]
        if len(rows) < max(3, len(self.levels) * 0.08):
            return None, "template", 0
        _, vertical, height, blue, density, horizontal = np.median(rows, axis=0)
        pairs = np.diff(samples[abs(samples[:, 1] - center) < 0.075], axis=0)
        pairs = pairs[pairs[:, 0] == 1]
        animation = "fade"
        if len(pairs) and abs(pairs[:, 1]).max() > 0.025:
            animation = "slide"
        elif len(pairs) and abs(pairs[:, 2]).max() > height * 0.38:
            animation = "pop"
        return (
            CaptionLook(
                x=max(20, min(80, round(horizontal * 100))),
                y=max(10, min(90, round(vertical * 100))),
                size=max(24, min(76, round(height * 900))),
                colour="#FFDD42" if blue < 125 else "#FFFFFF",
                bold=bool(density >= 20),
            ),
            animation,
            round(min(0.72, len(rows) / len(self.levels)), 2),
        )


def learn(asset, path, request: ReferenceRequest, category: Category) -> Learned:
    samples = PictureEvidence()
    control = RenderControl("eco", Event())
    if not heavy_work.acquire(blocking=False):
        raise EditConflict(
            "Wait for the current media job and retry reference analysis."
        )
    token = render_control.set(control)
    try:
        metrics = analyze_reference(
            asset,
            path,
            request,
            None,
            control,
            os.getenv("REELIO_FFMPEG", "ffmpeg"),
            lambda _: None,
            observe=samples,
        )
    except RenderFailed as error:
        raise InvalidEdit(str(error)) from error
    finally:
        render_control.reset(token)
        heavy_work.release()
    profile = profile_from_metrics(metrics, "Reference")
    caption, animation, caption_confidence = samples.caption()
    cuts = len(metrics.cuts)
    interval = (
        max(900, min(30000, round(profile.average_shot_us / 1000))) if cuts else None
    )
    levels = samples.levels
    fades = sum(
        v < 26
        and min(levels[i - 2], levels[i + 2]) > v + 26
        and (levels[i - 1] < levels[i - 2] or levels[i + 1] < levels[i + 2])
        for i, v in enumerate(levels)
        if 2 <= i < len(levels) - 2
    )
    # A gradual change across several frames is weak evidence of a dissolve.
    changes = samples.deltas
    blends = sum(
        9 < min(changes[i : i + 3])
        and max(changes[i : i + 3]) < 55
        and changes[i - 1] < 6
        and changes[i + 3] < 6
        for i in range(1, len(changes) - 3)
    )
    if not interval and (fades or blends):
        interval = max(
            900, min(30000, round(metrics.sampled_us / 1000 / (fades + blends + 1)))
        )
    transition = "fade_through_colour" if fades else "crossfade" if blends else "off"
    motion = [d for d in changes if d < 65]
    variations = sum(
        max(a, b) > max(12, 4 * min(a, b)) for a, b in zip(motion, motion[1:])
    )
    ramp = variations >= max(2, len(motion) * 0.08) and metrics.movement > 0.065
    center, margins, luma, spread, sharpness = np.median(samples.bands, axis=0)
    portrait = asset.resolution.height > asset.resolution.width
    # Persistent paired horizontal edges suggest an inset. Soft gradients
    # have smaller energy-weighted steps than a sharp enlarged background.
    seams = np.median(samples.seams, axis=0)
    upper = np.flatnonzero(seams > max(14, 3 * np.median(seams)))
    inset = portrait and any(
        0.18 <= top / len(seams) < 0.44
        and 0.55 < bottom / len(seams) <= 0.81
        and abs(top + bottom - len(seams)) < len(seams) * 0.04
        for top in upper
        for bottom in upper
    )
    bars = luma < 15 and spread < 12 and center > 1
    blurred = (
        portrait
        and (
            inset
            or (center > 2 and margins < center * 0.42)
            or (
                sharpness < 6
                and any(0.25 < i / len(seams) < 0.75 and seams[i] > 55 for i in upper)
            )
        )
        and sharpness < 18
        and luma > 18
        and spread > 5
    )
    backdrop = "blur" if blurred else "fill" if portrait and (inset or bars) else "crop"
    effect = (
        "letterbox"
        if bars and not portrait
        else "vignette"
        if not blurred and median(samples.corners) > 48
        else None
    )
    saturation = metrics.saturation
    grade = (
        "monochrome"
        if saturation < 0.08
        else "high-contrast"
        if metrics.contrast > 0.78
        else "cinematic"
        if category == "Cinematic"
        else "clean-product"
        if category == "Product"
        else "natural"
    )
    candidates = metrics.sampled_beat_candidates
    matches = metrics.beat_cut_matches or 0
    sync = candidates >= 4 and matches >= 2 and matches >= cuts * 0.55
    intensity = (
        "aggressive"
        if interval and interval < 2200
        else "cinematic"
        if category == "Cinematic"
        else "minimal"
        if not cuts and metrics.movement < 0.12
        else "balanced"
    )
    zooms = metrics.zoom_events
    recipe = EditRecipe(
        intensity=intensity,
        shot_interval_ms=interval,
        transitions=transition,
        beat_sync=sync,
        zoom=round(1 + min(0.32, (profile.zoom_per_minute or 0) * 0.008), 2),
        tracking="face"
        if category == "Podcast"
        else "action"
        if category in ("Gaming", "Anime")
        else "auto",
        shake=0.16 if profile.camera > 0.5 and category in ("Gaming", "Anime") else 0,
        speed="auto" if ramp else "off",
        sound_effects=False,
        stabilize=False,
        normalize=metrics.audio_rms_dbfs is not None and metrics.audio_rms_dbfs < -23,
        grade=grade,
        background=backdrop,
        caption=caption,
        typography=animation,
        effect=effect,
    )
    observations = []

    def add(key, score, note, limit):
        observations.append(
            Observation(technique=key, confidence=score, finding=note, limitation=limit)
        )

    add(
        "Rhythm",
        profile.confidence["pacing"],
        f"{cuts} abrupt changes. "
        + (
            f"Target spacing {interval / 1000:g} s."
            if interval
            else "Keep source pacing."
        ),
        "Flashes and fast motion can resemble cuts.",
    )
    add(
        "Transitions",
        0.52 if fades else 0.32 if blends else 0.3 if cuts else 0,
        f"{fades} dark dips and {blends} possible blends.",
        "Transition curves and custom masks cannot be recovered.",
    )
    add(
        "Camera",
        profile.confidence["camera"],
        f"Global motion {profile.camera:.0%}, {zooms} zoom events."
        if zooms is not None
        else "No reliable global feature tracks.",
        "Subject motion can look like camera movement.",
    )
    add(
        "Speed",
        0.28 if ramp else 0.1 if motion else 0,
        f"{variations} large motion changes. "
        + ("Suggest ramps." if ramp else "Keep normal speed."),
        "Original frame timing and intentional slow motion are ambiguous.",
    )
    add(
        "Captions",
        caption_confidence,
        f"Possible text at {caption.x}% across and {caption.y}% down, {animation} approximation."
        if caption
        else "No consistent caption band.",
        "Font, words and animation curves cannot be recovered. Supply source subtitles.",
    )
    add(
        "Grade",
        0.7,
        f"Saturation {saturation:.0%}, contrast {metrics.contrast:.0%}. Suggested {grade}.",
        "Lighting and the original LUT cannot be separated.",
    )
    add(
        "Background",
        0.62 if blurred or bars or inset else 0.32,
        "Soft upper and lower bands."
        if blurred
        else "Dark outer bands."
        if bars
        else "Sharp background around a centered inset."
        if inset
        else "No clear layered background.",
        "A flattened frame cannot prove layer synchronization.",
    )
    fixed = np.count_nonzero(samples.fixed_edges >= len(levels) * 0.9)
    overlay = len(levels) >= 6 and fixed >= 10 and (cuts or metrics.movement > 0.04)
    add(
        "Effects",
        0.4 if effect else 0.25 if overlay else 0.12,
        (f"Suggested {effect}." if effect else "No stable border or vignette detected.")
        + (" Possible fixed corner overlay." if overlay else ""),
        "Logos, custom graphics, particles and layered effects are omitted.",
    )
    add(
        "Audio",
        0.68 if sync else 0.35 if candidates else 0,
        f"{matches} cuts near {candidates} rhythmic onsets."
        if asset.has_audio
        else "Silent reference.",
        "Beat matches are estimates. Music, dialogue and sound effects cannot be isolated.",
    )
    return Learned(
        template=TechniqueTemplate(
            name=f"My {category.lower()} edit", category=category, recipe=recipe
        ),
        sampled_us=metrics.sampled_us,
        frames=metrics.frames,
        observations=tuple(observations),
    )

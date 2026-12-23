"""Immutable local template versions with self-contained rendered examples."""

import os
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
from time import monotonic
from uuid import UUID, uuid4

import numpy as np
from pydantic import Field, model_validator

from reelio_core.errors import EditConflict, ExportNotFound, InvalidEdit
from reelio_core.models import ProjectSettings, Resolution
from reelio_core.recipe import LibraryOrigin
from reelio_core.resources import heavy_work
from reelio_core.schema import SchemaV1
from reelio_core.store import ProjectStore
from reelio_render.control import RenderControl, render_control
from reelio_render.errors import RenderFailed
from reelio_render.ffmpeg import _run, build_plan, render_mp4

from .analysis import store_input
from .learning import TechniqueTemplate
from .models import TranscriptInput
from .production import whole_video
from .repository import Repository
from .templates import FullVideo

preview_worker = Lock()


class SaveTemplate(SchemaV1):
    template: TechniqueTemplate
    id: UUID | None = None
    expected_version: int = Field(default=0, strict=True, ge=0)

    @model_validator(mode="after")
    def validate_target(self):
        if bool(self.id) != bool(self.expected_version):
            raise ValueError(
                "To update a template, provide its ID and current version."
            )
        return self


class SavedTemplate(SchemaV1):
    id: UUID
    version: int = Field(ge=1, strict=True)
    template: TechniqueTemplate

    def recipe(self):
        return self.template.recipe.model_copy(
            update={
                "origin": LibraryOrigin(
                    id=self.id, version=self.version, name=self.template.name
                )
            }
        )


class Compatibility(SchemaV1):
    compatible: bool
    errors: list[str]
    warnings: list[str]


def compatibility(asset, template):
    errors, warnings = [], []
    recipe = template.recipe.resolve()
    if asset.kind != "video" or not asset.duration_us or not asset.resolution:
        errors.append("Choose a timed video with known dimensions.")
    else:
        if recipe.beat_sync and not asset.has_audio:
            warnings.append("This source is silent. Add music or use scene timing.")
        if recipe.speed != "off" and asset.duration_us < 2_000_000:
            warnings.append("This clip is too short for a speed ramp.")
        if (
            recipe.shot_interval_ms
            and recipe.shot_interval_ms * 1000 + 800_000 > asset.duration_us
        ):
            warnings.append(
                "The target is shorter than one full cut interval and its tail."
            )
        if recipe.caption:
            warnings.append(
                "Use timed captions from the new source to see caption styling."
            )
        if (
            recipe.background in ("blur", "fill")
            and asset.resolution.width * 16 == asset.resolution.height * 9
        ):
            warnings.append("The foreground covers the entire canvas on a 9:16 source.")
    return Compatibility(compatible=not errors, errors=errors, warnings=warnings)


def _demo(work: Path, ffmpeg: str):
    """A locally animated landscape. No network, user media or reference assets."""
    raw = work / "landscape.rgb"
    y, x = np.mgrid[:180, :320]
    with raw.open("wb") as stream:
        for frame in range(120):
            t = frame / 20
            sky = np.array([39, 48, 112]) + (y[:, :, None] / 180) * [222, 98, 21]
            sky[
                (x - 145 - 32 * np.sin(t)) ** 2 + (y - 64 - 8 * np.cos(t)) ** 2 < 25**2
            ] = [255, 222, 139]
            for i, colour in enumerate(([139, 83, 137], [78, 50, 111], [36, 32, 77])):
                horizon = (
                    94
                    + 29 * i
                    + 17 * np.sin(x / 42 + t * (i + 1))
                    + 8 * np.sin(x / 16 + t * 0.6)
                )
                sky[y > horizon] = colour
            sky[(y > 157 + 6 * np.sin(x / 20 + t * 4))] = [21, 24, 58]
            stream.write(sky.astype(np.uint8).tobytes())
    path = work / "landscape.mp4"
    _run(
        ffmpeg,
        [
            "-f",
            "rawvideo",
            "-s",
            "320x180",
            "-pix_fmt",
            "rgb24",
            "-r",
            "20",
            "-i",
            str(raw),
            "-f",
            "lavfi",
            "-i",
            r"aevalsrc=0.15*sin(2*PI*220*t)*lt(mod(t\,0.5)\,0.06):s=48000:d=6",
            "-threads",
            "1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(path),
        ],
        monotonic() + 45,
    )
    return path


def preview(template, folder, ffprobe):
    ffmpeg = os.getenv("REELIO_FFMPEG", "ffmpeg")
    with TemporaryDirectory(dir=folder) as temp:
        work = Path(temp)
        store = ProjectStore(work / "projects", ffprobe)
        parent = store.create("Technique demo", ProjectSettings())
        with heavy_work:
            demo = _demo(work, ffmpeg)
        (asset,) = store.import_generated(parent.id, [demo], lambda: None)
        repo = Repository(store, parent.id)
        store_input(
            repo,
            asset,
            TranscriptInput(
                asset_id=asset.id,
                cues=[
                    {"text": "Last light", "start_us": 250000, "end_us": 1400000},
                    {"text": "On the horizon", "start_us": 4350000, "end_us": 5700000},
                ],
            ),
        )
        request = FullVideo(
            asset_id=asset.id,
            plan={
                "template_id": "clean-captions",
                "revision": 0,
                "recipe": template.recipe,
                "output": {"width": 720},
            },
        )
        short = whole_video(store, repo, request).items[0].short
        project = store.load(short.project_id)
        with heavy_work:
            render_mp4(
                build_plan(project, resolution=Resolution(width=252, height=448)),
                partial(store.media_path, project.id),
                folder / "preview.mp4",
                ffmpeg,
            )


class Library:
    def __init__(self, store):
        self.root = store.root / ".editing-templates"
        self.ffprobe = store.ffprobe

    def get(self, key: UUID, version: int) -> SavedTemplate:
        path = self.root / str(key) / str(version) / "template.json"
        if not path.is_file():
            raise ExportNotFound("Template version not found.")
        return SavedTemplate(
            id=key,
            version=version,
            template=TechniqueTemplate.model_validate_json(path.read_bytes()),
        )

    def versions(self, key: UUID):
        path = self.root / str(key)
        return (
            sorted(
                (
                    int(v.name)
                    for v in path.iterdir()
                    if v.name.isdecimal() and (v / "template.json").is_file()
                ),
                reverse=True,
            )
            if path.is_dir()
            else []
        )

    def latest(self):
        if not self.root.exists():
            return []
        items = []
        for path in self.root.iterdir():
            try:
                key = UUID(path.name)
            except ValueError:
                continue
            if versions := self.versions(key):
                items.append(self.get(key, versions[0]))
        return sorted(items, key=lambda entry: entry.template.name.casefold())

    def save(self, body: SaveTemplate):
        key = body.id or uuid4()
        if not preview_worker.acquire(blocking=False):
            raise EditConflict(
                "A template preview is rendering. Retry after it finishes."
            )
        token = render_control.set(RenderControl("eco", Event()))
        try:
            versions = self.versions(key)
            if (versions[0] if versions else 0) != body.expected_version:
                raise EditConflict(
                    "Template changed. Refresh the library before saving."
                )
            version = body.expected_version + 1
            parent = self.root / str(key)
            parent.mkdir(parents=True, exist_ok=True)
            target = parent / str(version)
            # Publish both files together. Older versions are never overwritten.
            with TemporaryDirectory(dir=parent, prefix=".draft-") as d:
                folder = Path(d)
                preview(body.template, folder, self.ffprobe)
                (folder / "template.json").write_text(
                    body.template.model_dump_json(), encoding="utf-8"
                )
                try:
                    folder.rename(target)
                except OSError as error:
                    if target.exists():
                        raise EditConflict("Refresh the library and retry.") from error
                    raise
            return self.get(key, version)
        except RenderFailed as error:
            raise InvalidEdit(f"Template preview failed. {error}") from error
        finally:
            render_control.reset(token)
            preview_worker.release()

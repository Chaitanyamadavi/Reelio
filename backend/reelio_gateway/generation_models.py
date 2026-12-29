"""Portable instructions. All visual inputs are project asset IDs."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from reelio_core.battle import Take
from reelio_core.schema import Colour, SchemaV1, Timestamp

from .models import Digest, Name, Rate

WorkflowType = Literal[
    "text",
    "image",
    "stylize",
    "screenshot",
    "product",
    "promo",
    "intro",
    "outro",
    "background",
    "replace",
]
Engine = Literal["motion", "manual", "comfyui", "comfy_api"]
Prompt = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)
]


class Continuity(SchemaV1):
    direction: str = Field(default="", max_length=800)
    reference_id: UUID | None = None
    accent: Colour = "#6554DF"
    seed: int = Field(default=42, strict=True, ge=0, le=2147483647)


class Shot(SchemaV1):
    battle: Take | None = Field(default=None, exclude_if=lambda v: v is None)
    workflow: WorkflowType
    prompt: Prompt
    seconds: int = Field(default=4, strict=True, ge=1, le=30)
    engine: Engine = "motion"
    profile: Name | None = None
    source_id: UUID | None = None
    background_id: UUID | None = None
    take_id: UUID | None = None
    offset_ms: int = Field(default=0, strict=True, ge=0, le=86400000)
    style: Literal["cinema", "ink", "mono", "vivid"] = "cinema"
    movement: Literal["push", "pull", "pan", "still"] = "push"
    key_colour: Colour = "#00FF00"
    variant: int = Field(default=0, ge=0, le=999999, strict=True)

    @model_validator(mode="after")
    def inputs(self):
        if (self.engine in ("comfyui", "comfy_api")) != bool(self.profile):
            raise ValueError("Choose a model profile only for AI generation.")
        if (self.engine == "manual") != bool(self.take_id):
            raise ValueError("Select a finished take for manual generation.")
        if self.engine == "manual" and (self.source_id or self.background_id):
            raise ValueError("A manual take replaces scene inputs.")
        if self.engine != "manual":
            if (
                self.workflow in ("image", "screenshot", "stylize", "replace")
                and not self.source_id
            ):
                raise ValueError("This scene needs a source.")
            if (
                self.engine == "motion"
                and self.workflow in ("product", "promo")
                and not self.source_id
            ):
                raise ValueError("Import the product, screenshot or screen recording.")
            if self.source_id and self.workflow in ("text", "background"):
                raise ValueError("Use image or video generation for a visual input.")
            if self.background_id and (
                self.workflow != "replace" or self.engine != "motion"
            ):
                raise ValueError(
                    "Select an existing backdrop only for local replacement."
                )
        return self


class Generate(SchemaV1):
    kind: Literal["generate"] = "generate"
    continuity: Continuity = Continuity()
    shot: Shot
    reuse_from: UUID | None = None
    regenerated_from: UUID | None = None

    @property
    def remote(self):
        return self.shot.engine == "comfy_api" and self.reuse_from is None


class SceneResult(SchemaV1):
    kind: Literal["generate"] = "generate"
    asset_id: UUID
    sha256: Digest
    duration_us: int
    provider: Engine
    model: str
    estimated_usd: Rate
    reused: bool = False


class GenerationRequest(SchemaV1):
    request_id: UUID
    revision: Timestamp
    name: Annotated[str, StringConstraints(strip_whitespace=True)] = Field(
        default="Generated video",
        min_length=1,
        max_length=60,
        pattern=r"^[^\x00-\x1f]+$",
    )
    continuity: Continuity = Continuity()
    scenes: tuple[Shot, ...] = Field(min_length=1, max_length=30)
    previous: UUID | None = None
    regenerate: tuple[Annotated[int, Field(strict=True)], ...] = Field(
        default=(), max_length=30
    )

    @model_validator(mode="after")
    def selection(self):
        if bool(self.previous) != bool(self.regenerate) or any(
            i < 0 or i >= len(self.scenes) for i in self.regenerate
        ):
            raise ValueError("Select valid scene indices and a previous production.")
        return self


class Quote(SchemaV1):
    prompt: str
    seed: int
    destination: str
    model: str
    estimated_usd: Rate
    uploads: tuple[UUID, ...]
    disclosure: str
    digest: Digest


class GenerationApproval(SchemaV1):
    digest: Digest
    allow_external: bool = Field(strict=True)
    allow_cost: bool = Field(strict=True)
    allow_media: bool = Field(strict=True)

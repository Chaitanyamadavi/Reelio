"""Wire contracts shared by the registry, workflow engine and provider adapters."""

import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    StringConstraints,
    model_validator,
)

from reelio_director import agent

Capability = Literal[
    "text",
    "summary",
    "reasoning",
    "vision",
    "video",
    "embedding",
    "transcription",
    "speech",
    "image_generation",
    "video_generation",
]
Provider = Literal[
    "ollama",
    "ollama_api",
    "codex",
    "claude",
    "whisper",
    "flite",
    "comfyui",
    "comfy_api",
    "numpy",
]
Contract = Literal[
    "screenplay", "recommendation", "brief", "direction", "storyboard", "caption"
]
Digest = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]
Name = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,47}$")]
Rate = Annotated[FiniteFloat, Field(ge=0, le=1e6)]
MEDIA = {"vision", "video", "transcription"}
EXTERNAL = {"comfy_api", "ollama_api", "codex", "claude"}
LANGUAGE = ("text", "reasoning", "summary")
SUPPORT = {
    "numpy": ("summary",),
    "ollama": (*LANGUAGE, "vision", "video", "embedding"),
    "ollama_api": (*LANGUAGE, "vision", "video", "embedding"),
    "codex": LANGUAGE,
    "claude": LANGUAGE,
    "flite": ("speech",),
    "whisper": ("transcription",),
    "comfyui": ("image_generation", "video_generation"),
    "comfy_api": ("video_generation",),
}


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Answer(agent.StrictResponse):
    text: str = Field(min_length=1, max_length=64000)


class Brief(agent.StrictResponse):
    title: str = Field(min_length=1, max_length=120)
    summary: str = Field(min_length=1, max_length=2000)


class Recommendation(agent.StrictResponse):
    choice: str = Field(min_length=1, max_length=32)
    headline: str = Field(min_length=1, max_length=100)
    summary: str = Field(min_length=1, max_length=400)


class SceneNote(agent.StrictResponse):
    purpose: str = Field(min_length=1, max_length=200)
    line: str = Field(max_length=200)
    weight: int = Field(ge=1, le=5)


class ScriptAdvice(Recommendation):
    choice: Literal["chronological", "reverse"]
    beats: list[SceneNote] = Field(min_length=1, max_length=4)


CONTRACTS = {
    "screenplay": ScriptAdvice,
    "recommendation": Recommendation,
    "brief": Brief,
    "direction": agent.Direction,
    "storyboard": agent.StoryDirection,
    "caption": agent.CaptionDirection,
}


class Inference(Record):
    kind: Literal["model"] = "model"
    capability: Capability
    profile: Name | None = Field(None, exclude_if=lambda value: value is None)
    prompt: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=16000)
    ] = ""
    asset_id: UUID | None = None
    contract: Contract = "brief"

    @model_validator(mode="after")
    def valid(self):
        if self.capability != "transcription" and not self.prompt:
            raise ValueError("Provide model input.")
        if self.capability == "transcription" and self.prompt:
            raise ValueError("Transcription only accepts media.")
        if self.asset_id and self.capability not in MEDIA:
            raise ValueError("This capability does not take media.")
        if self.capability != "reasoning" and self.contract != "brief":
            raise ValueError("Only structured reasoning accepts an output contract.")
        return self

    @property
    def response_type(self):
        return (
            CONTRACTS[self.contract]
            if self.capability in ("reasoning", "summary")
            else Answer
        )


class Profile(Record):
    id: Name
    provider: Provider
    model: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}$")
    capabilities: tuple[Capability, ...] = Field(min_length=1, max_length=9)
    enabled: bool = True
    origin: str = ""
    port: int | None = Field(None, ge=1, le=65535)
    cpu: int = Field(1, ge=1, le=1024)
    ram_mib: int = Field(256, ge=1, le=1048576)
    gpu_mib: int = Field(0, ge=0, le=1048576)
    usd_per_scene: Rate | None = Field(None, exclude_if=lambda v: v is None)
    input_per_million: Rate | None = None
    output_per_million: Rate | None = None

    @property
    def external(self):
        return self.provider in EXTERNAL

    @property
    def endpoint(self):
        if self.provider in ("ollama_api", "comfy_api"):
            return self.origin
        if self.provider in {"ollama", "comfyui"}:
            return f"http://127.0.0.1:{self.port or (8188 if self.provider == 'comfyui' else 11434)}"
        return self.provider

    @model_validator(mode="after")
    def compatible(self):
        caps = set(self.capabilities)
        if caps - set(SUPPORT[self.provider]) or len(caps) != len(self.capabilities):
            raise ValueError("Invalid provider capabilities.")
        if self.provider in ("ollama_api", "comfy_api"):
            if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?", self.origin):
                raise ValueError("API profiles require a trusted HTTPS origin.")
            if self.origin == "https://ollama.com" and caps & {
                "reasoning",
                "summary",
                "embedding",
            }:
                raise ValueError("Use a supported hosted chat capability.")
        elif self.origin:
            raise ValueError("Only API profiles accept an origin.")
        if self.port and self.provider not in {"ollama", "comfyui"}:
            raise ValueError("Port overrides require a local service.")
        if self.provider == "ollama" and "cloud" in self.model.lower():
            raise ValueError("Use an external profile for cloud models.")
        if self.provider in {"codex", "claude"} and self.model != "default":
            raise ValueError("Agent clients use their own default model.")
        if self.provider == "numpy" and self.model != "lsa":
            raise ValueError("Select the local LSA summarizer.")
        if self.provider == "whisper" and self.model not in {"tiny", "base", "small"}:
            raise ValueError("Unsupported Whisper size.")
        if self.provider == "flite" and self.model not in {
            "slt",
            "kal",
            "awb",
            "rms",
            "kal16",
        }:
            raise ValueError("Unknown Flite voice.")
        if self.provider == "comfy_api" and (
            self.usd_per_scene is None or self.origin == "https://ollama.com"
        ):
            raise ValueError(
                "Set a trusted generation origin and an estimated price per scene."
            )
        if self.provider != "comfy_api" and self.usd_per_scene is not None:
            raise ValueError("Only remote generation accepts a scene rate.")
        if self.provider in ("comfyui", "comfy_api") and (
            len(caps) != 1 or not self.model.isidentifier()
        ):
            raise ValueError("Select one output and a local workflow name.")
        return self


class Settings(Record):
    profiles: tuple[Profile, ...] = Field(max_length=32)
    fallback: bool = False
    cache: bool = True

    @model_validator(mode="after")
    def distinct(self):
        if len(set(p.id for p in self.profiles)) != len(self.profiles):
            raise ValueError("Model identifiers must be unique.")
        return self


class Plan(Record):
    version: int
    digest: Digest
    routes: tuple[Profile, ...]
    external: bool
    disclosure: str


class Approval(Record):
    digest: Digest
    allow_external: bool = Field(default=False, strict=True)


class Tokens(Record):
    input_tokens: int | None = Field(None, ge=0)
    output_tokens: int | None = Field(None, ge=0)
    cost_usd: Rate | None = None


class Generated(Record):
    mime: Literal["audio/wav", "image/png", "video/mp4"]
    sha256: Digest
    size: int = Field(gt=0)


class Completion(Record):
    kind: Literal["model"] = "model"
    capability: Capability
    profile: Name
    provider: Provider
    model: str
    output: (
        Answer
        | Brief
        | ScriptAdvice
        | Recommendation
        | agent.Direction
        | agent.StoryDirection
        | agent.CaptionDirection
        | Generated
        | tuple[FiniteFloat, ...]
        | UUID
    )
    usage: Tokens
    latency_ms: int = Field(ge=0)


class Usage(Tokens):
    timestamp: float
    profile: Name
    provider: Provider
    model: str
    capability: Capability
    status: Literal[
        "success", "cached", "error", "unavailable", "capacity", "cancelled", "invalid"
    ]
    latency_ms: int

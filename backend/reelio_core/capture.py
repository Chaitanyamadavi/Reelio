from __future__ import annotations

import ipaddress
import os
import re
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from .schema import Colour, SchemaV1

URL = Annotated[str, StringConstraints(min_length=8, max_length=2048)]
Selector = Annotated[str, StringConstraints(min_length=1, max_length=240)]
Pixel = Annotated[int, Field(strict=True, ge=0, le=1920)]
ViewportPreset = Literal["desktop", "mobile", "custom"]
CaptureKind = Literal["screenshot", "element", "record", "brand"]


class Viewport(SchemaV1):
    preset: ViewportPreset = "desktop"
    width: Annotated[int, Field(strict=True, ge=240, le=1920)] | None = None
    height: Annotated[int, Field(strict=True, ge=240, le=1200)] | None = None

    @model_validator(mode="after")
    def custom_size(self):
        if self.preset == "custom" and (self.width is None or self.height is None):
            raise ValueError("A custom viewport needs width and height.")
        return self

    def size(self) -> dict[str, int]:
        width, height = {
            "desktop": (1280, 720),
            "mobile": (390, 844),
            "custom": (self.width, self.height),
        }[self.preset]
        return {"width": width, "height": height}


class Navigate(SchemaV1):
    operation: Literal["navigate"]
    url: URL


class Wait(SchemaV1):
    operation: Literal["wait"]
    ms: Annotated[int, Field(strict=True, gt=0, le=4000)]


class Scroll(SchemaV1):
    operation: Literal["scroll"]
    pixels: Annotated[int, Field(strict=True, ge=-3600, le=3600)]
    ms: Annotated[int, Field(strict=True, ge=0, le=1200)] = 350


class Target(SchemaV1):
    operation: Literal["click", "hover", "highlight"]
    selector: Selector


class Cursor(SchemaV1):
    operation: Literal["cursor"]
    x: Pixel
    y: Pixel


class Resize(SchemaV1):
    operation: Literal["viewport"]
    viewport: Viewport


class Screenshot(SchemaV1):
    operation: Literal["screenshot"]
    selector: Selector | None = None
    full_page: bool = False

    @model_validator(mode="after")
    def one_area(self):
        if self.selector and self.full_page:
            raise ValueError("Choose an element or full-page screenshot.")
        return self


class Recording(SchemaV1):
    operation: Literal["record"]
    duration_ms: Annotated[int, Field(strict=True, ge=500, le=12_000)] = 3000
    actions: Annotated[tuple[Action, ...], Field(max_length=16)] = ()


Action = Annotated[
    Navigate | Wait | Scroll | Target | Cursor | Resize,
    Field(discriminator="operation"),
]
Step = Annotated[
    Navigate | Wait | Scroll | Target | Cursor | Resize | Screenshot | Recording,
    Field(discriminator="operation"),
]
Recording.model_rebuild()


class CaptureRequest(SchemaV1):
    url: URL
    kind: CaptureKind = "screenshot"
    viewport: Viewport = Field(default_factory=Viewport)
    steps: Annotated[tuple[Step, ...], Field(max_length=24)] = ()
    mode: Literal["eco", "balanced", "performance"] = "eco"

    @model_validator(mode="after")
    def budget(self):
        shots = tuple(step for step in self.steps if isinstance(step, Screenshot))
        records = tuple(step for step in self.steps if isinstance(step, Recording))
        if len(shots) > 6 or len(records) > 1:
            raise ValueError("Capture up to six screenshots and one recording per job.")
        if self.kind == "element" and not any(step.selector for step in shots):
            raise ValueError("Element capture requires a screenshot selector.")
        if self.kind == "brand" and (shots or records):
            raise ValueError(
                "Brand analysis does not save media. Choose screenshot capture to save assets."
            )
        actions = (
            *self.steps,
            *(action for record in records for action in record.actions),
        )
        if sum(isinstance(action, Navigate) for action in actions) > 4:
            raise ValueError("Capture allows up to four additional navigations.")
        for action in actions:
            if isinstance(action, Target) and action.operation == "click":
                if not action.selector.strip():
                    raise ValueError("An approved click requires a selector.")
        return self


class BrandCandidates(SchemaV1):
    colours: Annotated[tuple[Colour, ...], Field(max_length=12)] = ()
    fonts: Annotated[
        tuple[Annotated[str, StringConstraints(pattern=r"^[\w -]{1,80}$")], ...],
        Field(max_length=12),
    ] = ()


class CaptureStatus(SchemaV1):
    id: UUID
    project_id: UUID
    kind: CaptureKind
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"] = "queued"
    stage: str = "Queued"
    progress: int = 0
    assets: tuple[UUID, ...] = ()
    brand: BrandCandidates | None = None
    error: str | None = None


def origin(url: str) -> tuple[str, str, int]:
    if any(ord(char) <= 32 or ord(char) >= 127 or char == "\\" for char in url):
        raise ValueError(
            "Enter a valid HTTP(S) URL. Encode spaces and non-ASCII characters."
        )
    parts = urlsplit(url)
    host = parts.hostname
    if (
        parts.scheme not in {"http", "https"}
        or not host
        or parts.username is not None
        or "%" in parts.netloc
    ):
        raise ValueError("Use an HTTP(S) URL without credentials.")
    if not re.fullmatch(r"[a-z0-9.:-]{1,253}", host):
        raise ValueError("Use a valid website hostname.")
    port = (
        parts.port
        if parts.port is not None
        else (443 if parts.scheme == "https" else 80)
    )
    if not 1 <= port <= 65535:
        raise ValueError("Invalid website port.")
    return parts.scheme, host.rstrip("."), port


def public_ip(raw: str) -> bool:
    address = ipaddress.ip_address(raw)
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped:
            return public_ip(str(address.ipv4_mapped))
        if (
            address not in ipaddress.IPv6Network("2000::/3")
            or address.sixtofour
            or address.teredo
        ):
            return False
    return address.is_global and not any(
        (
            address.is_multicast,
            address.is_reserved,
            address.is_loopback,
            address.is_link_local,
        )
    )


def capture_origin(
    url: str, development: tuple[str, str, int] | None = None
) -> tuple[str, str, int]:
    target = origin(url)
    scheme, host, port = target
    if development is not None:
        if target != development:
            raise ValueError(
                "A development capture can only access its configured origin."
            )
        return target
    if port != (443 if scheme == "https" else 80):
        raise ValueError("Public capture uses standard HTTP and HTTPS ports.")
    if (
        "." not in host
        and ":" not in host
        or host.endswith((".localhost", ".local", ".internal", ".home.arpa"))
    ):
        raise ValueError("Private and local website access is blocked.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return target
    if not public_ip(host):
        raise ValueError("Private and local website access is blocked.")
    return target


def development_origin(url: str) -> tuple[str, str, int] | None:
    target = origin(url)
    local_services = {
        int(port)
        for port in (
            os.getenv("UVICORN_PORT", "8000"),
            os.getenv("REELIO_WEB_PORT", "5173"),
        )
        if port.isdecimal()
    }
    for allowed in os.environ.get("REELIO_CAPTURE_DEV_ORIGINS", "").split(","):
        if not allowed.strip():
            continue
        configured = origin(allowed.strip())
        parts = urlsplit(allowed.strip())
        if (
            configured[0] != "http"
            or configured[1] not in {"127.0.0.1", "::1"}
            or configured[2] < 1024
            or parts.path not in {"", "/"}
            or parts.query
            or parts.fragment
        ):
            raise ValueError(
                "Configure development origins as HTTP loopback addresses with an explicit port above 1023."
            )
        if target == configured:
            if configured[2] in local_services:
                raise ValueError(
                    "Use a separate fixture port. Capturing the Reelio API or editor is blocked."
                )
            return configured
    return None


def request_origins(
    request: CaptureRequest, development
) -> frozenset[tuple[str, str, int]]:
    approved = {capture_origin(request.url, development)}
    for step in request.steps:
        operations = step.actions if isinstance(step, Recording) else (step,)
        for action in operations:
            if isinstance(action, Navigate):
                approved.add(capture_origin(action.url, development))
    return frozenset(approved)


def validate_plan(request: CaptureRequest) -> tuple[str, str, int] | None:
    development = development_origin(request.url)
    request_origins(request, development)
    return development

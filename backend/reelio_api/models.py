"""Editor configuration. Credential requests deliberately have no JSON body model."""

from fastapi import APIRouter, HTTPException, Query, Request

from reelio_core.errors import InvalidEdit
from reelio_gateway.models import SUPPORT, Name, Settings, Usage

from .security import editor_request

router = APIRouter(prefix="/api/models", tags=["models"])


def authorized(request):
    if not editor_request(request):
        raise HTTPException(403, "Configure providers in the local editor.")
    return request.app.state.gateway.registry


@router.get("")
def settings(request: Request):
    reg = request.app.state.gateway.registry
    version, config = reg.settings()
    return {
        "version": version,
        "settings": config,
        "support": SUPPORT,
        "origins": sorted(reg.origins),
        "encrypted_storage": reg.cipher is not None,
        "credentials": [
            p.id
            for p in config.profiles
            if p.provider in ("ollama_api", "comfy_api") and reg.key(p)
        ],
    }


@router.put("")
def configure(request: Request, version: int, body: Settings):
    authorized(request).configure(version, body)
    return settings(request)


@router.put("/{name}/credential")
async def credential(request: Request, version: int, name: Name):
    reg = authorized(request)
    raw = await request.body()
    if len(raw) > 4096 or not raw.isascii():
        raise InvalidEdit("Invalid credential.")
    reg.set_key(version, name, raw.decode("ascii"))
    return settings(request)


@router.get("/usage")
def history(
    request: Request, offset: int = Query(default=0, ge=0, le=10**8)
) -> list[Usage]:
    return request.app.state.gateway.registry.history(offset)

"""The local API's browser boundary. Native clients share the local-user trust boundary."""

import re
from time import monotonic

from fastapi import Request
from starlette.datastructures import Headers
from starlette.middleware.body_limit import RequestBodyLimitMiddleware
from starlette.responses import JSONResponse

LOCAL_HOST = re.compile(r"(?:127\.0\.0\.1|localhost|\[::1\])(?::([0-9]{1,5}))?\Z", re.I)
JSON_LIMIT = 4 * 1024**2
RAW_LIMIT = 16 * 1024**3
INPUTS_LIMIT = 16 * 1024**2
CHUNK_LIMIT = 8 * 1024**2
READ_METHODS = {"GET", "HEAD", "OPTIONS"}
BROWSER_HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    (b"cross-origin-resource-policy", b"same-origin"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
)
EDITOR_CSP = b"; ".join(
    (
        b"default-src 'self'",
        b"script-src 'self'",
        b"style-src 'self' 'unsafe-inline'",
        b"img-src 'self' data: blob:",
        b"media-src 'self' blob:",
        b"worker-src 'self' blob:",
        b"frame-src 'none'",
        b"object-src 'none'",
        b"base-uri 'none'",
        b"form-action 'self'",
        b"frame-ancestors 'none'",
    )
)
EDITOR_PERMISSIONS = b"camera=(), microphone=(), geolocation=(), payment=(), usb=()"


def editor_request(request: Request) -> bool:
    headers = request.headers
    return (
        headers.get("origin") == f"http://{headers.get('host')}"
        and headers.get("sec-fetch-site") == "same-origin"
        and headers.get("x-reelio-client") != "mcp"
    )


def _limit(path: str, method: str) -> int:
    if method == "POST" and (
        re.fullmatch(r"/api/projects/[^/]+/assets/?", path)
        or path == "/api/clipping/library/analyze"
    ):
        return RAW_LIMIT
    if method == "PUT" and "/clipping/inputs/" in path:
        return INPUTS_LIMIT
    if method == "PATCH" and "/clipping/uploads/" in path:
        return CHUNK_LIMIT
    return JSON_LIMIT


class LocalBoundary:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        hosts = headers.getlist("host")
        origins = headers.getlist("origin")
        host = hosts[0] if len(hosts) == 1 else ""
        match = LOCAL_HOST.fullmatch(host)
        error = None
        if not match or (match[1] and not 1 <= int(match[1]) <= 65535):
            error = (400, "Use a local Reelio host.")
        elif len(origins) > 1 or (origins and origins[0] != f"http://{host}"):
            error = (403, "Open Reelio from its local editor origin.")
        elif headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
            error = (403, "Cross-origin browser requests are blocked.")
        elif (
            scope["method"] not in READ_METHODS
            and headers.get("sec-fetch-site") == "none"
        ):
            error = (403, "Open the Reelio editor before changing a project.")

        limit = _limit(scope["path"], scope["method"])
        lengths = headers.getlist("content-length")
        if error is None and lengths:
            if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,18}", lengths[0]):
                error = (400, "Invalid request body size.")
            elif int(lengths[0]) > limit:
                error = (413, "This request exceeds Reelio's size limit.")

        async def protected_send(message):
            if message["type"] == "http.response.start":
                if (
                    message["status"] < 400
                    and headers.get("x-reelio-client") == "mcp"
                    and scope["path"].startswith("/api/projects")
                ):
                    scope["app"].state.mcp_activity = monotonic()
                content_type = Headers(scope=message).get("content-type", "")
                response_headers = message.setdefault("headers", [])
                response_headers.extend(BROWSER_HEADERS)
                if content_type.split(";", 1)[0].lower() == "text/html":
                    response_headers.extend(
                        (
                            (b"content-security-policy", EDITOR_CSP),
                            (b"permissions-policy", EDITOR_PERMISSIONS),
                        )
                    )
            await send(message)

        if error:
            status, detail = error
            await JSONResponse({"detail": detail}, status_code=status)(
                scope, receive, protected_send
            )
            return

        await RequestBodyLimitMiddleware(self.app, max_body_size=limit)(
            scope, receive, protected_send
        )

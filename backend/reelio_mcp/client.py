import os
import stat
from ipaddress import ip_address
from pathlib import Path
from typing import BinaryIO
from urllib.parse import urlsplit
from uuid import UUID

import anyio
import httpx
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import TypeAdapter

from reelio_core.models import MediaAsset
from reelio_core.store import MAX_MEDIA_BYTES

DEFAULT_API_URL = "http://127.0.0.1:8000"
PROJECTS_PATH = "/api/projects"


def loopback_origin(value: str) -> str:
    url = urlsplit(value)
    try:
        loopback = ip_address(url.hostname or "").is_loopback
        port = url.port
    except ValueError:
        loopback = False
        port = None
    if (
        not loopback
        or url.scheme != "http"
        or url.username is not None
        or url.path not in ("", "/")
        or url.query
        or url.fragment
        or port == 0
    ):
        raise ValueError("Use a loopback HTTP origin such as http://127.0.0.1:8000.")
    return f"http://{url.netloc}"


def open_authorized_media(source: str, roots: tuple[Path, ...]) -> BinaryIO:
    path = Path(source)
    if not roots:
        raise ToolError(
            "Media import is disabled. Configure at least one --media-root."
        )
    if not path.is_absolute() or ".." in path.parts:
        raise ToolError(
            "Use an absolute media path without parent-directory components."
        )
    if not any(path.is_relative_to(root) and path != root for root in roots):
        raise ToolError("The media path is outside the authorized import directories.")

    descriptor = None
    try:
        if path.resolve(strict=True) != path or path.is_symlink():
            raise ToolError(
                "Media paths must use real directories and files without symlinks."
            )
        expected = path.stat(follow_symlinks=False)
        if not stat.S_ISREG(expected.st_mode):
            raise ToolError("The media path must identify a regular file.")
        flags = os.O_RDONLY
        for name in ("O_NOFOLLOW", "O_NONBLOCK", "O_BINARY"):
            flags |= getattr(os, name, 0)
        descriptor = os.open(path, flags)
        actual = os.fstat(descriptor)
        if (
            not stat.S_ISREG(actual.st_mode)
            or not os.path.samestat(expected, actual)
            or path.resolve(strict=True) != path
        ):
            raise ToolError("The media path changed while being opened.")
        if not 0 < actual.st_size <= MAX_MEDIA_BYTES:
            raise ToolError(
                "The media file must be nonempty and within the Reelio media limit."
            )
        stream = os.fdopen(descriptor, "rb")
        descriptor = None
        return stream
    except (OSError, RuntimeError, ValueError) as error:
        raise ToolError("Could not open the authorized media file.") from error
    finally:
        if descriptor is not None:
            os.close(descriptor)


class ReelioClient:
    def __init__(self, http: httpx.AsyncClient, media_roots: tuple[Path, ...]):
        self.http = http
        self.media_roots = media_roots

    async def request[T](
        self,
        result: type[T],
        method: str,
        path: str = "",
        *,
        deadline: int = 10,
        base: str = PROJECTS_PATH,
        **options,
    ) -> T:
        try:
            with anyio.fail_after(deadline):
                response = await self.http.request(method, f"{base}{path}", **options)
        except (TimeoutError, httpx.TimeoutException) as error:
            raise ToolError(
                "Reelio did not reply before the deadline. Read the current project state before retrying a mutation."
            ) from error
        except httpx.RequestError as error:
            raise ToolError(
                "Could not reach the Reelio API. Start the local backend and check --api-url."
            ) from error

        if not response.is_success:
            try:
                detail = response.json().get("detail")
            except (ValueError, AttributeError):
                detail = None
            if isinstance(detail, str):
                raise ToolError(f"Reelio API {response.status_code}: {detail[:300]}")
            if isinstance(detail, list):
                problems = [
                    f"{'.'.join(map(str, item.get('loc', ())))}: {item.get('msg', 'Invalid value')}"
                    for item in detail[:3]
                    if isinstance(item, dict)
                ]
                if problems:
                    raise ToolError(
                        f"Reelio API {response.status_code}: {' | '.join(problems)[:400]}"
                    )
            raise ToolError(
                f"Reelio API rejected the request ({response.status_code})."
            )
        try:
            return TypeAdapter(result).validate_json(response.content)
        except ValueError as error:
            raise ToolError(
                "The Reelio API returned an unexpected response. Check that the API and MCP server are from the same Reelio version."
            ) from error

    async def import_file(self, project_id: UUID, source: str) -> MediaAsset:
        with open_authorized_media(source, self.media_roots) as stream:

            async def chunks():
                size = 0
                while chunk := await anyio.to_thread.run_sync(stream.read, 256 * 1024):
                    size += len(chunk)
                    if size > MAX_MEDIA_BYTES:
                        raise ToolError(
                            "The media file exceeded the media size limit during import."
                        )
                    yield chunk

            try:
                return await self.request(
                    MediaAsset,
                    "POST",
                    f"/{project_id}/assets",
                    deadline=60,
                    params={"filename": Path(source).name},
                    headers={"Content-Type": "application/octet-stream"},
                    content=chunks(),
                    timeout=httpx.Timeout(30, connect=3),
                )
            except OSError as error:
                raise ToolError("Could not read the authorized media file.") from error

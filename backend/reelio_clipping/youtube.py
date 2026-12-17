"""Optional outbound transfer of one explicitly confirmed local export."""

import json
import os
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from uuid import uuid4

from reelio_core.errors import InvalidEdit


def upload_private(path: Path, title: str, description: str) -> str:
    token = os.environ.get("REELIO_YOUTUBE_ACCESS_TOKEN", "").strip()
    if not token:
        raise InvalidEdit(
            "Set REELIO_YOUTUBE_ACCESS_TOKEN on the local server to enable private uploads."
        )
    boundary = uuid4().hex
    metadata = json.dumps(
        {
            "snippet": {"title": title, "description": description},
            "status": {"privacyStatus": "private"},
        }
    )
    prefix = (
        f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
        f"{metadata}\r\n--{boundary}\r\nContent-Type: video/mp4\r\n\r\n"
    ).encode()
    suffix = f"\r\n--{boundary}--\r\n".encode()

    def stream():
        yield prefix
        with path.open("rb") as video:
            while chunk := video.read(1024**2):
                yield chunk
        yield suffix

    # Fixed HTTPS destination, no redirects or retries. Never log bearer credentials.
    connection = HTTPSConnection("youtube.googleapis.com", timeout=120)
    try:
        connection.request(
            "POST",
            "/upload/youtube/v3/videos?uploadType=multipart&part=snippet,status&notifySubscribers=false",
            body=stream(),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": f"multipart/related; boundary={boundary}",
                "Content-Length": str(len(prefix) + path.stat().st_size + len(suffix)),
            },
        )
        response = connection.getresponse()
        if response.status not in (200, 201):
            raise InvalidEdit(
                f"YouTube rejected the upload (HTTP {response.status}). Check the token, channel and metadata."
            )
        result = json.loads(response.read(1024**2))
        if (
            not isinstance(result, dict)
            or not result.get("id")
            or result.get("status", {}).get("privacyStatus") != "private"
        ):
            raise InvalidEdit(
                "Private upload could not be confirmed. Check YouTube Studio before retrying."
            )
        return result["id"]
    except (OSError, HTTPException, ValueError) as error:
        raise InvalidEdit(
            "Upload interrupted. Check YouTube Studio before retrying."
        ) from error
    finally:
        connection.close()

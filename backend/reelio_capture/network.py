import asyncio
import socket
from contextlib import asynccontextmanager, suppress
from urllib.parse import urlsplit

from reelio_core.capture import capture_origin, public_ip

MAX_BYTES = 128 * 1024 * 1024
MAX_CONNECTIONS = 32
HEADER_LIMIT = 32 * 1024


async def resolve(host: str, port: int, development: bool) -> list[tuple]:
    loop = asyncio.get_running_loop()
    addresses = await asyncio.wait_for(
        loop.getaddrinfo(host, port, type=socket.SOCK_STREAM), timeout=4
    )
    if not addresses or (
        not development and any(not public_ip(item[4][0]) for item in addresses)
    ):
        raise ValueError("The website resolves to a blocked address.")
    return addresses


class CaptureProxy:
    def __init__(self, development, approved):
        self.development = development
        self.approved = approved
        self.remaining = MAX_BYTES
        self.handlers: set[asyncio.Task] = set()

    def target(self, url):
        target = capture_origin(url, self.development)
        if target not in self.approved:
            raise ValueError("This capture has no approval to contact that origin.")
        return target

    async def _open(self, target):
        _, host, port = target
        for family, protocol_type, protocol, _, address in await resolve(
            host, port, self.development is not None
        ):
            sock = socket.socket(family, protocol_type, protocol)
            sock.setblocking(False)
            try:
                await asyncio.wait_for(
                    asyncio.get_running_loop().sock_connect(sock, address), timeout=3
                )
                return await asyncio.open_connection(sock=sock)
            except OSError:
                sock.close()
            except BaseException:
                sock.close()
                raise
        raise OSError("Could not connect to the approved destination.")

    async def _pipe(self, source, destination):
        while block := await source.read(64 * 1024):
            self.remaining -= len(block)
            if self.remaining < 0:
                raise ValueError("Capture exceeded its network byte budget.")
            destination.write(block)
            await destination.drain()

    async def _serve(self, incoming, client):
        header = await incoming.readuntil(b"\r\n\r\n")
        first, *headers = header.decode("latin1").split("\r\n")
        method, url, _ = first.split(" ")
        if method == "CONNECT":
            target = self.target("https://" + url)
            parts = urlsplit("https://" + url)
            if parts.path or parts.query or parts.fragment:
                raise ValueError("Invalid proxy authority.")
        elif method in {"GET", "HEAD"}:
            target = self.target(url)
            parts = urlsplit(url)
            if target[0] != "http":
                raise ValueError("HTTPS requires a tunnel.")
        else:
            raise ValueError("Plain HTTP capture only supports reading pages.")
        remote, destination = await self._open(target)
        try:
            if method == "CONNECT":
                client.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                await client.drain()
                upload = asyncio.create_task(self._pipe(incoming, destination))
                download = asyncio.create_task(self._pipe(remote, client))
                try:
                    done, _ = await asyncio.wait(
                        (upload, download), return_when=asyncio.FIRST_COMPLETED
                    )
                    for task in done:
                        task.result()
                finally:
                    for task in (upload, download):
                        task.cancel()
                    await asyncio.gather(upload, download, return_exceptions=True)
            else:
                path = parts.path or "/"
                if parts.query:
                    path += "?" + parts.query
                allowed = {
                    "accept",
                    "accept-encoding",
                    "accept-language",
                    "user-agent",
                    "cookie",
                    "range",
                    "referer",
                    "if-none-match",
                    "if-modified-since",
                }
                forwarded = [
                    line
                    for line in headers
                    if line.partition(":")[0].lower() in allowed
                ]
                request = [
                    f"{method} {path} HTTP/1.1",
                    f"Host: {parts.netloc}",
                    "Connection: close",
                    *forwarded,
                    "",
                    "",
                ]
                destination.write("\r\n".join(request).encode("latin1"))
                await destination.drain()
                await self._pipe(remote, client)
        finally:
            destination.close()

    async def handle(self, incoming, client):
        task = asyncio.current_task()
        self.handlers.add(task)
        try:
            if len(self.handlers) > MAX_CONNECTIONS or self.remaining <= 0:
                raise ValueError("Capture network limit reached.")
            await asyncio.wait_for(self._serve(incoming, client), timeout=45)
        except (
            ValueError,
            OSError,
            TimeoutError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
        ):
            with suppress(OSError):
                client.write(
                    b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                )
                await client.drain()
        finally:
            self.handlers.discard(task)
            client.close()

    @asynccontextmanager
    async def serve(self):
        listener = await asyncio.start_server(
            self.handle, "127.0.0.1", 0, limit=HEADER_LIMIT
        )
        async with listener:
            try:
                yield f"http://127.0.0.1:{listener.sockets[0].getsockname()[1]}"
            finally:
                listener.close()
                tasks = tuple(self.handlers)
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

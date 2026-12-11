"""Private launcher. The supervisor owns stdin and reads the bound port from stdout."""

import json
import os
import socket
import sys
from pathlib import Path
from threading import Thread
from uuid import UUID

import uvicorn


def check_projects(root: Path) -> None:
    from reelio_core.store import ProjectStore

    store = ProjectStore(root)
    with store.lease():
        for entry in root.iterdir():
            try:
                identifier = UUID(entry.name)
            except ValueError:
                continue
            if str(identifier) == entry.name:
                store.project_snapshot(identifier)


def serve(port: int) -> None:
    with socket.socket() as listener:
        if os.name == "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        address = listener.getsockname()[1]
        os.environ["UVICORN_PORT"] = str(address)
        server = uvicorn.Server(
            uvicorn.Config(
                "reelio_api.main:app",
                access_log=False,
                proxy_headers=False,
                timeout_graceful_shutdown=10,
                headers=[("x-reelio-instance", os.environ["REELIO_INSTANCE_ID"])],
            )
        )

        def watch_parent() -> None:
            # Shutdown on a request or on EOF if the supervisor goes away.
            sys.stdin.buffer.read(1)
            server.should_exit = True

        print(json.dumps({"port": address}), flush=True)
        Thread(target=watch_parent, daemon=True).start()
        server.run(sockets=[listener])


if __name__ == "__main__":
    if sys.argv[1] == "check":
        check_projects(Path(sys.argv[2]))
    else:
        serve(int(sys.argv[2]))

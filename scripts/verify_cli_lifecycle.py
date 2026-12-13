"""Exercise lifecycle, recovery and preservation on an isolated packaged install."""

import argparse
import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import tarfile
import tempfile
from pathlib import Path
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import Request, urlopen


def verify(cli: Path, home: Path, update: Path, project: str) -> dict:
    base = [str(cli), "--home", str(home)]
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"VIRTUAL_ENV", "PYTHONPATH"}
    }

    def call(*args, successful=True):
        result = subprocess.run(
            [*base, *args],
            check=False,
            env=env,
            capture_output=True,
            text=True,
            timeout=150,
        )
        assert (result.returncode == 0) == successful, (
            args,
            result.stdout,
            result.stderr,
        )
        return result

    def current():
        return json.loads((home / "state/current.json").read_text())["id"]

    def hashes():
        return {
            str(file.relative_to(home)): hashlib.sha256(file.read_bytes()).hexdigest()
            for file in (home / "projects" / project).rglob("*")
            if file.is_file()
            and (
                file.name == "project.json"
                or file.parent.name == "media"
                or file.suffix.lower() in {".mp4", ".wav"}
            )
        }

    def status():
        return json.loads(call("status").stdout)

    with tarfile.open(update) as tar:
        names = set(tar.getnames())
        assert {
            "package/bin.mjs",
            "package/NOTICE",
            "package/manifest.json",
            "package/payload/backend/uv.lock",
            "package/payload/web/index.html",
        } <= names
        assert not any(
            set(name.split("/"))
            & {".venv", ".env", "node_modules", "tests", "__pycache__"}
            or name.endswith((".webm", ".tflite", ".exe"))
            or (
                name.endswith(".mp4")
                and not re.fullmatch(
                    r"package/payload/web/assets/(?:reelio-demo|clean-cut(?:-before)?|caption-studio|"
                    r"podcast-polish|cinematic-intro|product-showcase|custom|kinetic-caption-reel|"
                    r"creator-process-reel|rapid-product-reel|micro-story-reel|recap-montage)-[A-Za-z0-9_-]+\.mp4",
                    name,
                )
            )
            for name in names
        )
        assert all(member.isfile() or member.isdir() for member in tar.getmembers())

    running = status()
    assert running["state"] == "ready"
    call("update", "--rollback", "--yes", successful=False)
    selected = current()
    media = next(
        file
        for file in (home / "projects" / project / "media").iterdir()
        if file.is_file()
    ).read_bytes()
    url = running["url"].split("/#")[0]

    def api(path, method="GET", data=None):
        headers = {"content-type": "application/json"} if isinstance(data, dict) else {}
        body = json.dumps(data).encode() if isinstance(data, dict) else data
        with urlopen(
            Request(url + path, data=body, headers=headers, method=method), timeout=5
        ) as response:
            return json.load(response)

    upload_project = api(
        "/api/projects", "POST", {"name": "Packaged resumable upload"}
    )["id"]
    uploads = f"/api/projects/{upload_project}/clipping/uploads"
    draft = api(uploads, "POST", {"filename": "Restart résumé.mp4", "size": len(media)})
    upload = f"{uploads}/{draft['id']}"
    assert api(upload + "?offset=0", "PATCH", media[:4096])["offset"] == 4096
    if os.name == "posix":
        os.kill(running["supervisorPid"], signal.SIGKILL)
        deadline = monotonic() + 10
        while monotonic() < deadline:
            try:
                api("/api/health")
            except URLError:
                break
            sleep(0.1)
        else:
            raise AssertionError(
                "The backend did not shut down when its supervisor exited"
            )
    else:
        call("stop")
    call("start", "--port", str(running["port"]))
    assert api(upload)["offset"] == 4096
    assert api(upload + "?offset=4096", "PATCH", media[4096:])["offset"] == len(media)
    assert (
        api(upload + "/complete", "POST")["asset"]["filename"] == "Restart résumé.mp4"
    )
    call("stop")
    baseline = hashes()
    assert baseline and any("exports/" in name for name in baseline)

    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        call("start", "--port", str(port), successful=False)
        # The unrelated listening socket remains functional.
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            assert status()["state"] == "stopped"
        assert b"Address already in use" in call("logs").stdout.encode()

    call("setup", "--repair", "--offline", "--uv", "/missing/uv", successful=False)
    assert current() == selected and hashes() == baseline

    if os.name == "posix":
        # Isolate the deliberately interrupted process tree from the test runner.
        with tempfile.TemporaryDirectory(prefix="reelio-interrupt-") as staging:
            script = Path(staging) / "uv"
            script.write_text(
                '#!/bin/sh\nif [ "$1" = --version ]; then echo "uv 0.13.12"; exit 0; fi\nexec sleep 90\n'
            )
            script.chmod(0o700)
            process = subprocess.Popen(
                [*base, "setup", "--repair", "--offline", "--uv", str(script)],
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
            )
            try:
                deadline = monotonic() + 15
                while monotonic() < deadline:
                    if any(
                        not (directory / "ready.json").is_file()
                        for directory in (home / "apps").iterdir()
                    ):
                        break
                    if process.poll() is not None:
                        raise AssertionError("Setup stopped before installation")
                    sleep(0.1)
                else:
                    raise AssertionError(
                        "Setup did not reach isolated runtime creation"
                    )
            finally:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=10)
        assert current() == selected and hashes() == baseline
        call("setup", "--repair", "--offline")
        selected = current()

    checksum = hashlib.sha512(update.read_bytes()).hexdigest()
    call(
        "update",
        "--from",
        str(update),
        "--sha512",
        "0" * 128,
        "--yes",
        "--offline",
        successful=False,
    )
    assert current() == selected and hashes() == baseline
    manifest = home / "projects" / project / "project.json"
    original = manifest.read_bytes()
    document = json.loads(original)
    document["schema_version"] = 999
    manifest.write_text(json.dumps(document), encoding="utf-8")
    try:
        incompatible = call(
            "update",
            "--from",
            str(update),
            "--sha512",
            checksum,
            "--yes",
            "--offline",
            successful=False,
        )
        assert "project schema" in incompatible.stderr
        assert current() == selected
    finally:
        manifest.write_bytes(original)
    call("update", "--from", str(update), "--sha512", checksum, "--yes", "--offline")
    upgraded = current()
    assert upgraded.split("_")[0] != selected.split("_")[0] and hashes() == baseline
    call("start")
    with urlopen(
        status()["url"].split("/#")[0] + f"/api/projects/{project}/integrity", timeout=5
    ) as response:
        assert json.load(response)["valid"]
    call("stop")
    call("update", "--rollback", "--yes")
    assert current() == selected and hashes() == baseline

    call("uninstall", successful=False)
    call("uninstall", "--yes")
    assert not list((home / "apps").iterdir()) and hashes() == baseline
    call("setup", "--offline")
    call("start")
    with urlopen(
        status()["url"].split("/#")[0] + f"/api/projects/{project}/snapshot", timeout=5
    ) as response:
        assert json.load(response)["revision"] >= 1
    call("stop")
    assert hashes() == baseline
    return {
        "project": project,
        "project_and_media_files_verified": len(baseline),
        "upgraded": upgraded.split("_")[0],
        "port_conflict": "unrelated listener preserved",
        "resumable_after_restart": "verified",
        "failed_install": "preserved",
        "interrupted_setup": "recovered",
        "invalid_checksum": "rejected",
        "incompatible_schema": "rejected",
        "rollback": "verified",
        "reinstall": "verified",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("home", type=Path)
    parser.add_argument("update", type=Path)
    parser.add_argument("project")
    args = parser.parse_args()
    print(json.dumps(verify(args.cli, args.home, args.update, args.project), indent=2))

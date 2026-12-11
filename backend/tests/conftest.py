import io
import shutil
import struct
import wave
import zlib

import pytest


@pytest.fixture
def wav_bytes():
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(4000))
    return buffer.getvalue()


@pytest.fixture
def png_bytes():
    def chunk(kind, data):
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(7)))
        + chunk(b"IEND", b"")
    )


@pytest.fixture
def ffprobe():
    from subprocess import run

    executable = shutil.which("ffprobe")
    if executable is None:
        pytest.skip("FFprobe is needed for media integration tests")
    result = run(
        [executable, "-protocols"],
        capture_output=True,
        check=True,
        text=True,
        timeout=10,
    )
    if "fd" not in result.stdout.split():
        pytest.skip(
            "FFprobe with the fd protocol is needed for media integration tests"
        )
    return executable


@pytest.fixture(autouse=True)
def isolated_default_project_directory(tmp_path, monkeypatch):
    from reelio_api import projects
    from reelio_core.store import ProjectStore

    monkeypatch.setattr(projects, "store", ProjectStore(tmp_path / "default-projects"))

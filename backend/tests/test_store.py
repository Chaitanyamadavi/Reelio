import asyncio
from pathlib import Path
from uuid import uuid4

import pytest

from reelio_core.errors import (
    InvalidMedia,
    MediaTooLarge,
    ProbeUnavailable,
    ProjectNotFound,
    StorageError,
)
from reelio_core.models import ProjectSettings
from reelio_core.store import ProjectStore


async def chunks(data):
    for offset in range(0, len(data), 128):
        yield data[offset : offset + 128]


def test_persists_and_reloads_project(tmp_path):
    root = tmp_path / "projects"
    store = ProjectStore(root)
    assert store.list_projects() == []
    first = store.create("First", ProjectSettings())
    second = store.create("Second", ProjectSettings())

    reloaded = ProjectStore(root)
    assert [item.id for item in reloaded.list_projects()] == [second.id, first.id]
    assert reloaded.load(first.id) == first
    assert first.timeline.tracks == ()
    assert first.created_at == first.updated_at
    assert (root / str(first.id) / "project.json").is_file()
    with pytest.raises(ProjectNotFound):
        store.load(uuid4())
    with pytest.raises(ProjectNotFound):
        store.load("../outside")


def test_import_copies_original_and_persists_metadata(
    tmp_path, ffprobe, wav_bytes, png_bytes
):
    original = tmp_path / "original.wav"
    original.write_bytes(wav_bytes)
    mtime = original.stat().st_mtime_ns
    store = ProjectStore(tmp_path / "projects", ffprobe)
    project = store.create("Media", ProjectSettings())
    audio = asyncio.run(
        store.import_media(project.id, original.name, chunks(original.read_bytes()))
    )
    image = asyncio.run(store.import_media(project.id, "still.png", chunks(png_bytes)))

    assert original.read_bytes() == wav_bytes
    assert original.stat().st_mtime_ns == mtime
    assert audio.kind == "audio"
    assert audio.duration_us == 250_000
    assert audio.has_audio and audio.audio_codec == "pcm_s16le"
    assert image.kind == "image"
    assert image.duration_us is None and image.frame_rate is None
    assert image.resolution.model_dump() == {"width": 2, "height": 1}
    assert image.video_codec == "png"
    assert not image.has_audio

    folder = store.root / str(project.id) / "media"
    assert (folder / str(audio.id)).read_bytes() == wav_bytes
    assert (folder / str(image.id)).read_bytes() == png_bytes
    loaded = ProjectStore(store.root).load(project.id)
    assert loaded.assets == (audio, image)
    assert loaded.timeline == project.timeline
    assert loaded.created_at == project.created_at
    assert loaded.updated_at > project.updated_at


def test_concurrent_imports_preserve_both_updates(tmp_path, ffprobe, wav_bytes):
    store = ProjectStore(tmp_path, ffprobe)
    project = store.create("Concurrent", ProjectSettings())

    async def import_both():
        await asyncio.gather(
            store.import_media(project.id, "one.wav", chunks(wav_bytes)),
            store.import_media(project.id, "two.wav", chunks(wav_bytes)),
        )

    asyncio.run(import_both())
    assert {asset.filename for asset in store.load(project.id).assets} == {
        "one.wav",
        "two.wav",
    }


def test_bad_data_and_external_references_leave_no_files(tmp_path, ffprobe, wav_bytes):
    original = tmp_path / "external.wav"
    original.write_bytes(wav_bytes)
    store = ProjectStore(tmp_path / "projects", ffprobe)
    project = store.create("Invalid media", ProjectSettings())

    for filename, data in (
        ("broken.mp4", b"This is not a video"),
        ("empty.wav", b""),
        ("../escape.wav", wav_bytes),
        ("folder\\escape.wav", wav_bytes),
        (
            "playlist.m3u8",
            f"#EXTM3U\n#EXTINF:1,\n{original.as_uri()}\n#EXT-X-ENDLIST\n".encode(),
        ),
        ("list.ffconcat", f"ffconcat version 1.0\nfile '{original}'\n".encode()),
    ):
        with pytest.raises(InvalidMedia):
            asyncio.run(store.import_media(project.id, filename, chunks(data)))

    assert store.load(project.id) == project
    assert list((store.root / str(project.id) / "media").iterdir()) == []
    assert original.read_bytes() == wav_bytes


def test_missing_probe_and_large_import_clean_up(tmp_path, wav_bytes, monkeypatch):
    store = ProjectStore(tmp_path, str(tmp_path / "missing-ffprobe"))
    project = store.create("Dependency", ProjectSettings())
    with pytest.raises(ProbeUnavailable, match="Install FFprobe"):
        asyncio.run(store.import_media(project.id, "audio.wav", chunks(wav_bytes)))

    monkeypatch.setattr("reelio_core.store.MAX_MEDIA_BYTES", 128)
    with pytest.raises(MediaTooLarge):
        asyncio.run(store.import_media(project.id, "audio.wav", chunks(wav_bytes)))

    assert list((tmp_path / str(project.id) / "media").iterdir()) == []
    assert store.load(project.id) == project


def test_failed_atomic_replace_preserves_manifest_and_removes_new_copy(
    tmp_path, ffprobe, wav_bytes, monkeypatch
):
    store = ProjectStore(tmp_path, ffprobe)
    project = store.create("Atomic", ProjectSettings())
    directory = tmp_path / str(project.id)
    original_json = (directory / "project.json").read_bytes()

    def fail_replace(self, target):
        assert target == directory / "project.json"
        assert self.parent == directory
        raise OSError("Simulated replace failure")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(StorageError):
        asyncio.run(store.import_media(project.id, "audio.wav", chunks(wav_bytes)))
    assert (directory / "project.json").read_bytes() == original_json
    assert list((directory / "media").iterdir()) == []
    assert list(directory.glob("*.tmp")) == []


def test_project_and_media_symlinks_are_rejected(tmp_path, wav_bytes):
    store = ProjectStore(tmp_path / "projects")
    project = store.create("Local", ProjectSettings())
    external = tmp_path / "external"
    external.mkdir()
    outside_id = uuid4()
    try:
        (store.root / str(outside_id)).symlink_to(external, target_is_directory=True)
        (store.root / str(project.id) / "media").symlink_to(
            external, target_is_directory=True
        )
    except OSError:
        pytest.skip("Symlinks are unavailable on this platform")

    with pytest.raises(ProjectNotFound):
        store.load(outside_id)
    with pytest.raises(StorageError, match="media directory"):
        asyncio.run(store.import_media(project.id, "audio.wav", chunks(wav_bytes)))
    assert list(external.iterdir()) == []
    assert [summary.id for summary in store.list_projects()] == [project.id]


def test_discovery_only_parses_changed_manifests(tmp_path, monkeypatch):
    store = ProjectStore(tmp_path)
    first = store.create("One", ProjectSettings())
    second = store.create("Two", ProjectSettings())
    assert len(store.list_projects()) == 2
    reads = []
    load = store.load

    def counted(identifier):
        reads.append(identifier)
        return load(identifier)

    monkeypatch.setattr(store, "load", counted)
    assert len(store.list_projects()) == 2
    assert not reads
    manifest = tmp_path / str(first.id) / "project.json"
    replacement = tmp_path / "replacement"
    replacement.write_bytes(manifest.read_bytes().replace(b'"One"', b'"New"'))
    replacement.replace(manifest)
    assert {item.name for item in store.list_projects()} == {"New", "Two"}
    assert reads == [first.id]
    manifest.write_bytes(b"broken")
    assert [item.id for item in store.list_projects()] == [second.id]
    manifest.unlink()
    manifest.symlink_to(tmp_path / str(second.id) / "project.json")
    assert [item.id for item in store.list_projects()] == [second.id]

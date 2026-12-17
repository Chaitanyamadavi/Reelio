import json
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from reelio_api import clipping
from reelio_api.main import app
from reelio_api.projects import get_project_store
from reelio_clipping import youtube
from reelio_clipping.models import Batch, BatchItem, Short
from reelio_clipping.repository import Repository
from reelio_core.errors import InvalidEdit
from reelio_core.models import ProjectSettings
from reelio_core.store import ProjectStore


def test_private_only_streaming_upload(monkeypatch, tmp_path):
    video = tmp_path / "example.mp4"
    video.write_bytes(b"local-video" * 100000)
    client = Mock()
    monkeypatch.setattr(youtube, "HTTPSConnection", client)
    monkeypatch.delenv("REELIO_YOUTUBE_ACCESS_TOKEN", raising=False)
    with pytest.raises(InvalidEdit, match="ACCESS_TOKEN"):
        youtube.upload_private(video, "Test", "Description")
    client.assert_not_called()
    monkeypatch.setenv("REELIO_YOUTUBE_ACCESS_TOKEN", "fake")
    response = client.return_value.getresponse.return_value
    response.status = 200
    response.read.return_value = b'{"id":"fake","status":{"privacyStatus":"private"}}'
    assert youtube.upload_private(video, "Test", "Description") == "fake"
    client.assert_called_once_with("youtube.googleapis.com", timeout=120)
    args, kwargs = client.return_value.request.call_args
    assert args[0] == "POST" and "notifySubscribers=false" in args[1]
    data = b"".join(kwargs["body"])
    assert len(data) == int(kwargs["headers"]["Content-Length"])
    assert video.read_bytes() in data
    assert json.loads(data.split(b"\r\n\r\n")[1].split(b"\r\n")[0]) == {
        "snippet": {"title": "Test", "description": "Description"},
        "status": {"privacyStatus": "private"},
    }
    response.status = 401
    with pytest.raises(InvalidEdit, match="401"):
        youtube.upload_private(video, "Test", "Description")


def test_editor_confirmation_and_approval_required(monkeypatch, tmp_path):
    store = ProjectStore(tmp_path / "projects")
    parent = store.create("Source", ProjectSettings()).id
    child = store.create("Short", ProjectSettings()).id
    revision = store.timeline_state(child).revision
    repo = Repository(store, parent)
    short = Short(
        project_id=child,
        revision=revision,
        name="Draft",
        candidate_id=uuid4(),
        title="Test",
    )
    item = BatchItem(
        project_id=child,
        revision=revision,
        name="Test",
        status="succeeded",
        export_id=uuid4(),
    )
    batch = Batch(id=uuid4(), project_id=parent, mode="eco", items=(item,))

    def save(draft):
        with repo.connect(write=True) as db:
            db.execute(
                "INSERT OR REPLACE INTO shorts VALUES (?,?)",
                (str(child), draft.model_dump_json()),
            )

    save(short)
    monkeypatch.setitem(app.dependency_overrides, get_project_store, lambda: store)
    monkeypatch.setattr(clipping.batches, "get", lambda *args: batch)
    video = tmp_path / "clip.mp4"
    monkeypatch.setattr(clipping.batches, "video", lambda *args: (video, "Test"))
    upload = Mock(return_value="test-id")
    monkeypatch.setattr(clipping, "upload_private", upload)
    url = f"/api/projects/{parent}/clipping/shorts/{child}/exports/{batch.id}/youtube"
    body = {
        "revision": revision,
        "title": "Test",
        "description": "",
        "confirm_private_upload": True,
    }
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.post(url, json=body).status_code == 403
        client.headers.update(
            {"origin": "http://127.0.0.1", "sec-fetch-site": "same-origin"}
        )
        assert client.post(url, json=body).status_code == 422
        save(short.model_copy(update={"review": "approved"}))
        assert (
            client.post(url, json={**body, "confirm_private_upload": False}).status_code
            == 422
        )
        assert client.post(url, json={**body, "title": "Changed"}).status_code == 422
        assert client.post(url, json={**body, "privacy": "public"}).status_code == 422
        upload.assert_not_called()
        assert client.post(url, json=body).json() == {"id": "test-id"}
        upload.assert_called_once_with(video, "Test", "")

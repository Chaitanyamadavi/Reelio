from fastapi.testclient import TestClient

from reelio_api.main import app


def test_health():
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}

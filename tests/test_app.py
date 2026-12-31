import pytest
from fastapi.testclient import TestClient

from app.main import app


def test_index_names_the_pod_and_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POD_NAME", "app-1")
    monkeypatch.setenv("NODE_NAME", "spot-1")
    response = TestClient(app).get("/")
    assert response.status_code == 200
    assert response.json() == {"pod": "app-1", "server": "spot-1"}


def test_healthz() -> None:
    assert TestClient(app).get("/healthz").status_code == 200

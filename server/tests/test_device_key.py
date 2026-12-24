import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.main import app, require_device_key
from app.settings import settings

KEY = "clave-de-prueba"
OFFSET = {"device_id": "sim-1", "offset_c": 0.2}
WRITE_PATHS = ["/api/v2/records", "/api/v2/heartbeat", "/api/telemetry", "/api/config/offset"]


@pytest.fixture(autouse=True)
def real_device_key(skip_device_key, monkeypatch):
    monkeypatch.delitem(app.dependency_overrides, require_device_key)
    monkeypatch.setattr(settings, "device_api_key", KEY)


def test_all_write_routes_are_covered():
    writes = {route.path for route in app.routes
              if isinstance(route, APIRoute) and route.methods - {"GET", "HEAD"}}
    assert writes == set(WRITE_PATHS)


@pytest.mark.parametrize("path", WRITE_PATHS)
@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "otra"}, {"X-API-Key": b"\xf1"}])
def test_write_without_valid_key_is_rejected(path, headers):
    with TestClient(app) as client:
        assert client.post(path, json={}, headers=headers).status_code == 401


def test_valid_key_is_accepted():
    with TestClient(app) as client:
        response = client.post("/api/config/offset", json=OFFSET, headers={"X-API-Key": KEY})
        assert response.status_code == 200


@pytest.mark.parametrize("configured", [None, ""])
def test_unconfigured_key_rejects_writes(monkeypatch, configured):
    monkeypatch.setattr(settings, "device_api_key", configured)
    with TestClient(app) as client:
        response = client.post("/api/config/offset", json=OFFSET, headers={"X-API-Key": ""})
        assert response.status_code == 503


def test_reading_and_downloading_need_no_key():
    params = {"device_id": "sim-1", "record_type": "event"}
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/api/v2/records", params=params).status_code == 200
        assert client.get("/api/v2/records.csv", params=params).status_code == 200
        assert client.get("/api/v2/devices/sim-1/status").status_code == 200

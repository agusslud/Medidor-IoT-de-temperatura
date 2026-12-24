import sqlite3
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.settings import settings

BOOT = str(uuid4())
T0 = datetime(2026, 11, 12, 12, tzinfo=UTC)


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


def base(sequence, boot):
    return {"device_id": "sim-1", "boot_id": boot, "sequence": sequence,
            "uptime_ms": sequence * 600_000, "time_quality": "synchronized",
            "observed_at": (T0 + timedelta(minutes=10 * sequence)).isoformat()}


def send(client, *temperatures, first=0, boot=BOOT, **extra):
    """One summary per temperature; None means a window without valid samples."""
    for sequence, value in enumerate(temperatures, first):
        item = {**base(sequence, boot), "type": "temperature_summary",
                "temperature_last_c": value, "temperature_min_c": value,
                "temperature_max_c": value, "valid_samples": 0 if value is None else 10,
                "sensor_status": "FAULT" if value is None else "OK",
                "power_source": "MAIN_POWER", **extra}
        assert client.post("/api/v2/records", json=item).status_code == 201


def alarms(client, kind):
    """(start, end) as summary positions; end is None while the alarm is active."""
    def position(moment):
        return moment and (datetime.fromisoformat(moment["observed_at"]) - T0).seconds // 600
    items = client.get("/api/v2/alarms", params={"device_id": "sim-1"}).json()
    return [(position(a["started"]), position(a["ended"])) for a in items if a["type"] == kind]


@pytest.mark.parametrize(("temperatures", "expected"), [
    ((4, 9, 4, 9, 4), []),
    ((4, 9, 9), [(1, None)]),
    ((4, 1, 1, 4), [(1, 3)]),
    ((2, 8, 2, 8), []),
    ((9, None, 9, None), [(0, None)]),
    ((9, 9, 4, 9, 9), [(3, None), (0, 2)]),
])
def test_temperature_alarm(client, temperatures, expected):
    send(client, *temperatures)
    assert alarms(client, "temperature_out_of_range") == expected


def test_threshold_is_configurable(client, monkeypatch):
    monkeypatch.setattr(settings, "out_of_range_minutes", 25)
    send(client, 9, 9)
    assert alarms(client, "temperature_out_of_range") == []
    send(client, 9, first=2)
    assert alarms(client, "temperature_out_of_range") == [(0, None)]


def test_late_delivery_corrects_the_alarm(client):
    send(client, 9, 9)
    send(client, 4, first=5)
    assert alarms(client, "temperature_out_of_range") == [(0, 5)]
    send(client, 4, first=2)
    assert alarms(client, "temperature_out_of_range") == [(0, 2)]


def test_alarm_continues_after_device_restart(client):
    send(client, 9, first=5)
    send(client, 9, boot=str(uuid4()), first=6)
    assert alarms(client, "temperature_out_of_range") == [(5, None)]


def test_unknown_time_is_not_invented(client):
    send(client, 9, 9, observed_at=None, time_quality="unknown")
    (alarm,) = client.get("/api/v2/alarms", params={"device_id": "sim-1"}).json()
    assert alarm["started"]["observed_at"] is None
    assert alarm["started"]["received_at"]


def test_sensor_alarm_from_event_and_summary(client):
    event = {**base(1, BOOT), "type": "event", "event_type": "sensor_fault"}
    client.post("/api/v2/records", json=event)
    assert alarms(client, "sensor_fault") == [(1, None)]
    send(client, None, 4, first=2)
    assert alarms(client, "sensor_fault") == [(1, 3)]


def test_contact_alarm_is_active_then_kept_in_history(client, database_path):
    heartbeat = {"type": "heartbeat", "device_id": "sim-1", "boot_id": BOOT, "uptime_ms": 1,
                 "buffered_records": 0, "sensor_status": "OK", "power_source": "MAIN_POWER"}

    def contact():
        items = client.get("/api/v2/alarms", params={"device_id": "sim-1"}).json()
        return [a["ended"] is None for a in items if a["type"] == "contact_lost"]

    assert contact() == []
    for _ in range(2):
        client.post("/api/v2/heartbeat", json=heartbeat)
    assert contact() == []
    past = (datetime.now(UTC) - timedelta(minutes=11)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    with sqlite3.connect(database_path) as database:
        database.execute("UPDATE latest_heartbeat_v2 SET received_at = ?", (past,))
    assert contact() == [True]
    client.post("/api/v2/heartbeat", json=heartbeat)
    assert contact() == [False]


def test_devices_are_independent(client):
    send(client, 9, 9)
    assert client.get("/api/v2/alarms", params={"device_id": "other"}).json() == []
    assert client.get("/api/v2/alarms").status_code == 422

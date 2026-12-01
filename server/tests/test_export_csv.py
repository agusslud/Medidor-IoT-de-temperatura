import sqlite3
from datetime import UTC, datetime

from fastapi.testclient import TestClient
from test_api_v2 import sample

from app.export_csv import csv_filename
from app.main import app

URL = "/api/v2/records.csv"
BASE = {"device_id": "sim-1", "record_type": "temperature_summary"}


def post(client, **changes):
    item = sample()
    item.update(changes)
    assert client.post("/api/v2/records", json=item).status_code == 201
    return item


def lines(response):
    return response.content.decode("utf-8-sig").split("\r\n")[:-1]


def test_headers_bom_separator_decimal_comma_and_argentine_time():
    with TestClient(app) as client:
        post(client, observed_at="2026-10-26T15:10:00Z", time_quality="synchronized",
             temperature_last_c=4.25, temperature_min_c=4.0, temperature_max_c=5.5)
        response = client.get(URL, params=BASE)
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    disposition = response.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="sim-1_temperature_summary_')
    assert disposition.endswith('.csv"')
    assert response.content.startswith(b"\xef\xbb\xbf")
    header, row = lines(response)
    assert header.split(";")[:3] == [
        "Medición (hora Argentina)", "Recepción (hora Argentina)", "Calidad de hora"]
    cells = row.split(";")
    assert cells[0] == "2026-10-26 12:10:00"
    assert cells[2] == "sincronizada"
    assert cells[3:6] == ["4,25", "4,0", "5,5"]


def test_period_start_included_end_excluded_and_unknown_time_by_reception(database_path):
    with TestClient(app) as client:
        for sequence, instant in enumerate(
            ("2026-11-12T12:00:00Z", "2026-11-12T13:00:00Z", "2026-11-12T11:00:00Z", None)
        ):
            post(client, sequence=sequence, observed_at=instant,
                 time_quality="synchronized" if instant else "unknown")
        period = {"start": "2026-11-12T12:00:00Z", "end": "2026-11-12T13:00:00Z"}
        observed = lines(client.get(URL, params={**BASE, **period}))
        assert len(observed) == 2
        assert observed[1].split(";")[-1] == "0"
        everything = lines(client.get(URL, params={**BASE, "time_basis": "received"}))
        unknown = [row.split(";") for row in everything[1:] if row.startswith(";")]
        assert len(everything) == 5
        assert len(unknown) == 1
        assert unknown[0][0] == ""
        assert unknown[0][2] == "desconocida"
        with sqlite3.connect(database_path) as db:
            db.execute("UPDATE telemetry_v2 SET received_at='2026-11-12T12:30:00Z'")
        received = client.get(URL, params={**BASE, "time_basis": "received", **period})
        assert len(lines(received)) == 5


def test_event_columns_include_lost_count():
    with TestClient(app) as client:
        event = {key: sample()[key] for key in ("schema_version", "device_id", "boot_id", "uptime_ms")}
        event.update(type="event", event_type="records_lost", lost_count=7, sequence=3,
                     observed_at="2026-11-12T12:00:00Z", time_quality="synchronized")
        assert client.post("/api/v2/records", json=event).status_code == 201
        response = client.get(URL, params={**BASE, "record_type": "event"})
    header, row = lines(response)
    columns = header.split(";")
    cells = row.split(";")
    assert columns[3] == "Evento" and columns[6] == "Registros perdidos"
    assert cells[3] == "records_lost" and cells[6] == "7" and cells[8] == "3"


def test_validation_errors():
    with TestClient(app) as client:
        assert client.get(URL, params={"device_id": "sim-1"}).status_code == 422
        assert client.get(URL, params={**BASE, "start": "2026-11-12T00:00:00"}).status_code == 422
        assert client.get(URL, params={**BASE, "start": "2026-11-13T00:00:00Z",
                                       "end": "2026-11-12T00:00:00Z"}).status_code == 422


def test_filename_is_sanitized():
    name = csv_filename("=a b/..", "event", datetime(2026, 11, 12, 15, 5, tzinfo=UTC))
    assert name == "_a_b____event_20261112-1205.csv"


def test_empty_period_has_only_header():
    with TestClient(app) as client:
        response = client.get(URL, params=BASE)
    assert len(lines(response)) == 1


def test_more_than_500_rows_are_all_exported():
    with TestClient(app) as client:
        for sequence in range(520):
            post(client, sequence=sequence, observed_at="2026-11-12T12:00:00Z",
                 time_quality="synchronized")
        response = client.get(URL, params=BASE)
    assert len(lines(response)) == 521

"""SQLite storage for v2 records, independent of the legacy telemetry table."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from typing import Literal

from .contract_v2 import Event, Heartbeat, HistoryItem, HistoryPage, LastHeartbeat, Summary
from .database import connect


def initialize_v2(connection: sqlite3.Connection) -> None:
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS telemetry_v2 (
          id INTEGER PRIMARY KEY,
          device_id TEXT NOT NULL,
          boot_id TEXT NOT NULL,
          sequence TEXT NOT NULL,
          record_type TEXT NOT NULL,
          received_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
          payload TEXT NOT NULL,
          UNIQUE(device_id, boot_id, sequence)
        );
        CREATE INDEX IF NOT EXISTS idx_v2_device_received
          ON telemetry_v2(device_id, received_at);
        CREATE TABLE IF NOT EXISTS latest_heartbeat_v2 (
          device_id TEXT PRIMARY KEY,
          received_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
          boot_id TEXT NOT NULL,
          buffered_records TEXT NOT NULL,
          sensor_status TEXT NOT NULL,
          power_source TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS contact_losses_v2 (
          id INTEGER PRIMARY KEY,
          device_id TEXT NOT NULL,
          started_at TEXT NOT NULL,
          ended_at TEXT NOT NULL
        );
    """)
    connection.commit()


def save_heartbeat(database_path: str, heartbeat: Heartbeat, timeout_seconds: int) -> None:
    with closing(connect(database_path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        previous = connection.execute(
            "SELECT received_at FROM latest_heartbeat_v2 WHERE device_id = ?",
            (heartbeat.device_id,),
        ).fetchone()
        connection.execute(
            """
            INSERT INTO latest_heartbeat_v2
              (device_id, boot_id, buffered_records, sensor_status, power_source)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(device_id) DO UPDATE SET
              received_at = excluded.received_at,
              boot_id = excluded.boot_id,
              buffered_records = excluded.buffered_records,
              sensor_status = excluded.sensor_status,
              power_source = excluded.power_source
            """,
            (
                heartbeat.device_id,
                str(heartbeat.boot_id),
                str(heartbeat.buffered_records),
                heartbeat.sensor_status,
                heartbeat.power_source,
            ),
        )
        if previous is None:
            return
        # Only the latest heartbeat is kept, so record the gap before it is forgotten.
        start = previous["received_at"]
        end = connection.execute(
            "SELECT received_at FROM latest_heartbeat_v2 WHERE device_id = ?",
            (heartbeat.device_id,),
        ).fetchone()["received_at"]
        gap = datetime.fromisoformat(end) - datetime.fromisoformat(start)
        if gap.total_seconds() >= timeout_seconds:
            connection.execute(
                "INSERT INTO contact_losses_v2(device_id, started_at, ended_at) VALUES (?, ?, ?)",
                (heartbeat.device_id, start, end),
            )


def read_heartbeat(database_path: str, device_id: str) -> LastHeartbeat | None:
    with closing(connect(database_path)) as connection:
        row = connection.execute(
            "SELECT received_at, boot_id, buffered_records, sensor_status, power_source "
            "FROM latest_heartbeat_v2 WHERE device_id = ?",
            (device_id,),
        ).fetchone()
    return LastHeartbeat.model_validate(dict(row)) if row is not None else None


def save_record(database_path: str, record: Summary | Event) -> tuple[str, int]:
    # Per-request connections avoid sharing transactions between concurrent requests.
    payload = json.dumps(record.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    key = (record.device_id, str(record.boot_id), str(record.sequence))
    with closing(connect(database_path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        existing = connection.execute(
            "SELECT id, payload FROM telemetry_v2 WHERE device_id=? AND boot_id=? AND sequence=?",
            key,
        ).fetchone()
        if existing:
            result = "duplicate" if existing["payload"] == payload else "conflict"
            return result, existing["id"]
        cursor = connection.execute(
            "INSERT INTO telemetry_v2(device_id, boot_id, sequence, record_type, payload) "
            "VALUES (?, ?, ?, ?, ?)", (*key, record.type, payload),
        )
        return "stored", int(cursor.lastrowid)


def _utc_sort_key(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        instant = datetime.fromisoformat(value)
        # SQLite has historically interpreted date strings without an offset as UTC.
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=UTC)
        return instant.astimezone(UTC).isoformat(timespec="microseconds")
    except (ValueError, OverflowError):
        return None


def record_history(
    database_path: str, device_id: str, record_type: str | None,
    time_basis: Literal["observed", "received"], start: datetime | None,
    end: datetime | None, limit: int | None, offset: int,
) -> HistoryPage:
    time_column = "json_extract(payload, '$.observed_at')" if time_basis == "observed" else "received_at"
    # Only fixed SQL expressions are interpolated; user input is bound as parameters.
    # julianday() and strftime() round sub-millisecond fractions. Fixed-width UTC keys
    # preserve the full precision of the timestamps accepted by the API.
    instant = f"utc_sort_key({time_column})"
    conditions = ["device_id = ?", f"{instant} IS NOT NULL"]
    parameters: list[object] = [device_id]
    if record_type is not None:
        conditions.append("record_type = ?")
        parameters.append(record_type)
    for boundary, operator in ((start, ">="), (end, "<")):
        if boundary is not None:
            conditions.append(f"{instant} {operator} ?")
            parameters.append(boundary.astimezone(UTC).isoformat(timespec="microseconds"))
    query = ("SELECT id, received_at, payload FROM telemetry_v2 WHERE "
             + " AND ".join(conditions)
             + f" ORDER BY {instant} DESC, id DESC")
    if limit is not None:
        query += " LIMIT ? OFFSET ?"
        parameters.extend((limit + 1, offset))
    with closing(connect(database_path)) as connection:
        connection.create_function("utc_sort_key", 1, _utc_sort_key, deterministic=True)
        rows = connection.execute(query, parameters).fetchall()
    return HistoryPage(
        items=[HistoryItem(id=row["id"], received_at=row["received_at"],
                           record=json.loads(row["payload"])) for row in rows[:limit]],
        next_offset=offset + limit if limit is not None and len(rows) > limit else None,
    )

"""Alarms derived from stored v2 records, so late deliveries correct them by themselves."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from math import ceil
from typing import Literal

from pydantic import BaseModel

from .database import connect
from .settings import Settings

SUMMARY_MINUTES = 10
LOOKBACK = timedelta(days=30)


class Moment(BaseModel):
    observed_at: datetime | None  # None: the device did not know the time.
    received_at: datetime


class Alarm(BaseModel):
    type: Literal["temperature_out_of_range", "sensor_fault", "contact_lost"]
    started: Moment
    ended: Moment | None  # None: still active.


def _ordered_records(rows: list[sqlite3.Row]) -> list[tuple[dict, Moment]]:
    """Order by boot and device sequence: delivery order and clocks are not reliable."""
    boots: dict[str, int] = {}
    records = []
    for row in rows:
        record = json.loads(row["payload"])
        rank = boots.setdefault(record["boot_id"], len(boots))
        moment = Moment(observed_at=record["observed_at"], received_at=row["received_at"])
        records.append(((rank, record["sequence"]), record, moment))
    records.sort(key=lambda item: item[0])
    return [(record, moment) for _, record, moment in records]


def _temperature_alarms(records: list[tuple[dict, Moment]], config: Settings) -> list[Alarm]:
    needed = ceil(config.out_of_range_minutes / SUMMARY_MINUTES)
    alarms: list[Alarm] = []
    started, count = None, 0
    for record, moment in records:
        # Without a valid reading there is no evidence that the temperature recovered.
        if record["type"] != "temperature_summary" or record["temperature_last_c"] is None:
            continue
        if config.temperature_min_c <= record["temperature_last_c"] <= config.temperature_max_c:
            if count >= needed:
                alarms[-1].ended = moment
            count = 0
            continue
        if count == 0:
            started = moment
        count += 1
        if count == needed:
            alarms.append(Alarm(type="temperature_out_of_range", started=started, ended=None))
    return alarms


def _sensor_alarms(records: list[tuple[dict, Moment]]) -> list[Alarm]:
    alarms: list[Alarm] = []
    active = False
    for record, moment in records:
        if record["type"] == "temperature_summary":
            fault = record["sensor_status"] == "FAULT"
        elif record["event_type"] in ("sensor_fault", "sensor_recovered"):
            fault = record["event_type"] == "sensor_fault"
        else:
            continue
        if fault and not active:
            alarms.append(Alarm(type="sensor_fault", started=moment, ended=None))
        elif active and not fault:
            alarms[-1].ended = moment
        active = fault
    return alarms


def _contact_alarm(start: str, end: str | None) -> Alarm:
    return Alarm(type="contact_lost", started=Moment(observed_at=start, received_at=start),
                 ended=Moment(observed_at=end, received_at=end) if end else None)


def list_alarms(config: Settings, device_id: str, now: datetime) -> list[Alarm]:
    """Active alarms first, then the most recent ones; covers the last 30 days."""
    since = (now - LOOKBACK).strftime("%Y-%m-%dT%H:%M:%S")
    with closing(connect(config.database_path)) as connection:
        rows = connection.execute(
            "SELECT received_at, payload FROM telemetry_v2 "
            "WHERE device_id = ? AND received_at >= ? ORDER BY id", (device_id, since),
        ).fetchall()
        losses = connection.execute(
            "SELECT started_at, ended_at FROM contact_losses_v2 "
            "WHERE device_id = ? AND ended_at >= ?", (device_id, since),
        ).fetchall()
        last = connection.execute(
            "SELECT received_at FROM latest_heartbeat_v2 WHERE device_id = ?", (device_id,),
        ).fetchone()
    records = _ordered_records(rows)
    alarms = _temperature_alarms(records, config) + _sensor_alarms(records)
    alarms += [_contact_alarm(row["started_at"], row["ended_at"]) for row in losses]
    if last is not None:
        age = (now - datetime.fromisoformat(last["received_at"])).total_seconds()
        if age >= config.heartbeat_timeout_seconds:
            alarms.append(_contact_alarm(last["received_at"], None))
    return sorted(alarms, reverse=True, key=lambda alarm: (
        alarm.ended is None, alarm.started.observed_at or alarm.started.received_at))

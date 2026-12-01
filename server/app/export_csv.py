"""CSV export of v2 history for Excel in Spanish: ';' separator, decimal comma."""

import csv
import io
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from .contract_v2 import HistoryItem

LOCAL_TIMEZONE = ZoneInfo("America/Argentina/Buenos_Aires")
QUALITY = {"synchronized": "sincronizada", "estimated": "estimada", "unknown": "desconocida"}

SUMMARY_COLUMNS = (
    "Medición (hora Argentina)", "Recepción (hora Argentina)", "Calidad de hora",
    "Última °C", "Mínima °C", "Máxima °C", "Muestras válidas", "Estado del sensor",
    "Alimentación", "Arranque", "Secuencia",
)
EVENT_COLUMNS = (
    "Medición (hora Argentina)", "Recepción (hora Argentina)", "Calidad de hora",
    "Evento", "Temperatura °C", "Alimentación", "Registros perdidos", "Arranque", "Secuencia",
)


def _local_time(value: datetime | None) -> str:
    if value is None:
        return ""
    return value.astimezone(LOCAL_TIMEZONE).strftime("%Y-%m-%d %H:%M:%S")


def _number(value: float | None) -> str:
    return "" if value is None else str(value).replace(".", ",")


def _summary_row(item: HistoryItem) -> list[str]:
    r = item.record
    return [
        _local_time(r.observed_at), _local_time(item.received_at), QUALITY[r.time_quality],
        _number(r.temperature_last_c), _number(r.temperature_min_c),
        _number(r.temperature_max_c), _number(r.valid_samples), str(r.sensor_status),
        str(r.power_source), str(r.boot_id), str(r.sequence),
    ]


def _event_row(item: HistoryItem) -> list[str]:
    r = item.record
    return [
        _local_time(r.observed_at), _local_time(item.received_at), QUALITY[r.time_quality],
        str(r.event_type), _number(r.temperature_c), str(r.power_source),
        _number(r.lost_count), str(r.boot_id), str(r.sequence),
    ]


def export_csv(record_type: str, items: list[HistoryItem]) -> str:
    columns, to_row = (
        (SUMMARY_COLUMNS, _summary_row) if record_type == "temperature_summary"
        else (EVENT_COLUMNS, _event_row)
    )
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(columns)
    writer.writerows(to_row(item) for item in items)
    return buffer.getvalue()


def csv_filename(device_id: str, record_type: str, now: datetime) -> str:
    safe_device = re.sub(r"[^A-Za-z0-9_-]", "_", device_id)
    stamp = now.astimezone(LOCAL_TIMEZONE).strftime("%Y%m%d-%H%M")
    return f"{safe_device}_{record_type}_{stamp}.csv"

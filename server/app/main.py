from contextlib import asynccontextmanager, closing
from datetime import UTC, datetime
from pathlib import Path as FilePath
from secrets import compare_digest
from typing import Annotated, Literal

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Path, Query, Response, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime

from .alarms import Alarm, list_alarms
from .contract_v2 import DeviceStatus, Event, Heartbeat, HeartbeatReply, HistoryPage, Summary
from .database import connect, history, initialize, save_telemetry, set_config
from .export_csv import csv_filename, export_csv
from .schemas import OffsetConfigIn, TelemetryIn
from .settings import settings
from .storage_v2 import initialize_v2, read_heartbeat, record_history, save_heartbeat, save_record


@asynccontextmanager
async def lifespan(app: FastAPI):
    with closing(connect(settings.database_path)) as connection:
        initialize(connection)
        initialize_v2(connection)
    yield


app = FastAPI(title="Farmacia Cold Chain Monitor", version="0.1.0", lifespan=lifespan)
static_directory = FilePath(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=static_directory), name="static")


def require_device_key(x_api_key: Annotated[str | None, Header()] = None) -> None:
    if not settings.device_api_key:
        raise HTTPException(status_code=503, detail="DEVICE_API_KEY is not configured")
    if not compare_digest((x_api_key or "").encode(), settings.device_api_key.encode()):
        raise HTTPException(status_code=401, detail="invalid device key")


device_only = [Depends(require_device_key)]


@app.get("/", include_in_schema=False)
def dashboard() -> FileResponse:
    return FileResponse(static_directory / "index.html")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/v2/records", status_code=status.HTTP_201_CREATED, dependencies=device_only)
def create_record_v2(
    item: Annotated[Summary | Event, Body(discriminator="type")], response: Response,
) -> dict[str, object]:
    result, record_id = save_record(settings.database_path, item)
    if result == "conflict":
        raise HTTPException(status_code=409, detail="record identity already has different content")
    if result == "duplicate":
        response.status_code = status.HTTP_200_OK
    return {"result": result, "id": record_id}


@app.post("/api/v2/heartbeat", response_model=HeartbeatReply, dependencies=device_only)
def heartbeat_v2(item: Heartbeat) -> HeartbeatReply:
    save_heartbeat(settings.database_path, item, settings.heartbeat_timeout_seconds)
    # A running system clock alone does not prove NTP synchronization.
    return HeartbeatReply(server_time=None, time_quality="unknown")


def utc_now() -> datetime:
    return datetime.now(UTC)


@app.get("/api/v2/devices/{device_id:path}/status")
def device_status_v2(device_id: Annotated[str, Path(min_length=1, max_length=80)]) -> DeviceStatus:
    last_heartbeat = read_heartbeat(settings.database_path, device_id)
    timeout = settings.heartbeat_timeout_seconds
    state: Literal["never_seen", "recent", "stale"] = "never_seen"
    if last_heartbeat is not None:
        age = (utc_now() - last_heartbeat.received_at).total_seconds()
        state = "recent" if 0 <= age < timeout else "stale"
    return DeviceStatus(
        device_id=device_id, state=state, timeout_seconds=timeout, last_heartbeat=last_heartbeat,
    )


@app.get("/api/v2/alarms")
def alarms_v2(device_id: Annotated[str, Query(min_length=1, max_length=80)]) -> list[Alarm]:
    return list_alarms(settings, device_id, utc_now())


def _utc_period(
    start: datetime | None, end: datetime | None,
) -> tuple[datetime | None, datetime | None]:
    start = start.astimezone(UTC) if start else None
    end = end.astimezone(UTC) if end else None
    if start is not None and end is not None and start > end:
        raise HTTPException(status_code=422, detail="start must not be after end")
    return start, end


@app.get("/api/v2/records", response_model=HistoryPage)
def history_v2(
    device_id: Annotated[str, Query(min_length=1, max_length=80)],
    record_type: Literal["temperature_summary", "event"] | None = None,
    time_basis: Literal["observed", "received"] = "observed",
    start: AwareDatetime | None = None, end: AwareDatetime | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> HistoryPage:
    start, end = _utc_period(start, end)
    return record_history(settings.database_path, device_id, record_type,
                          time_basis, start, end, limit, offset)


@app.get("/api/v2/records.csv")
def history_csv_v2(
    device_id: Annotated[str, Query(min_length=1, max_length=80)],
    record_type: Literal["temperature_summary", "event"],
    time_basis: Literal["observed", "received"] = "observed",
    start: AwareDatetime | None = None, end: AwareDatetime | None = None,
) -> Response:
    start, end = _utc_period(start, end)
    page = record_history(settings.database_path, device_id, record_type,
                          time_basis, start, end, None, 0)
    # The BOM lets Excel detect UTF-8 when the file is opened with a double click.
    content = ("\ufeff" + export_csv(record_type, page.items)).encode("utf-8")
    filename = csv_filename(device_id, record_type, utc_now())
    return Response(content, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.post("/api/telemetry", status_code=status.HTTP_201_CREATED, dependencies=device_only)
def create_telemetry(item: TelemetryIn) -> dict[str, object]:
    if item.sensor_status == "OK" and item.temperature is None:
        raise HTTPException(status_code=422, detail="temperature is required when sensor is OK")
    with closing(connect(settings.database_path)) as database:
        record_id = save_telemetry(database, item)
    return {"id": record_id, "accepted": True}


@app.get("/api/temperature/history")
def temperature_history(device_id: str, limit: int = 500) -> list[dict[str, object]]:
    if not 1 <= limit <= 10_000:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 10000")
    with closing(connect(settings.database_path)) as database:
        return [dict(row) for row in history(database, device_id, limit)]


@app.post("/api/config/offset", dependencies=device_only)
def set_offset(item: OffsetConfigIn) -> dict[str, object]:
    with closing(connect(settings.database_path)) as database:
        set_config(database, f"offset:{item.device_id}", str(item.offset_c))
    # The ESP32 will fetch this setting through an authenticated config endpoint
    # introduced once device credentials have been selected.
    return {"device_id": item.device_id, "offset_c": item.offset_c}

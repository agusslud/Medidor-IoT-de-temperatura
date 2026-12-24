"""Run an accelerated device outage against a temporary local HTTP server."""

import json
import os
import socket
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from .contract_simulation import CircularQueue, Record
from .contract_v2 import Event, Heartbeat, Summary


class LocalAPI:
    def __init__(self, directory: Path):
        self.directory = directory
        self.port = 0
        self.device_key = token_hex(32)
        self.opener = build_opener(ProxyHandler({}))

    def request(self, path, message=None):
        request = Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=message.model_dump_json().encode() if message else None,
            headers={"Content-Type": "application/json", "X-API-Key": self.device_key},
        )
        with self.opener.open(request, timeout=2) as response:
            return response.status, json.load(response)

    def receive(self, record: Record):
        try:
            status, body = self.request("/api/v2/records", record)
        except HTTPError as error:
            if error.code == 409:
                error.close()
                return "conflict"
            raise
        result = body["result"]
        if (status, result) not in ((201, "stored"), (200, "duplicate")):
            raise RuntimeError(f"Confirmación inesperada: {status}, {body}")
        return result

    @contextmanager
    def running(self) -> Iterator[None]:
        with socket.create_server(("127.0.0.1", self.port)) as listener:
            self.port = listener.getsockname()[1]
            fd = listener.fileno()
            process = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "app.main:app",
                 "--app-dir", str(Path(__file__).resolve().parents[1]),
                 "--fd", str(fd), "--log-level", "warning"],
                pass_fds=(fd,), cwd=self.directory,
                env={
                    **os.environ,
                    "DATABASE_PATH": str(self.directory / "scenario.db"),
                    "HEARTBEAT_TIMEOUT_SECONDS": "1",
                    "DEVICE_API_KEY": self.device_key,
                },
            )
        try:
            deadline = monotonic() + 10
            while process.poll() is None and monotonic() < deadline:
                try:
                    self.request("/health")
                except (URLError, TimeoutError):
                    sleep(0.05)
                else:
                    break
            else:
                raise RuntimeError("El servidor temporal no inició")
            yield
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def simulate() -> dict[str, int]:
    device_id = "ESP32_SIMULADO"
    boot_id = uuid4()
    latest = datetime.now(UTC)
    cutoff = latest - timedelta(hours=25, minutes=10)
    queue = CircularQueue()

    def summary(window: int, *, fault: bool = False) -> Summary:
        temperature = None if fault else 4.2
        return Summary(
            device_id=device_id, boot_id=boot_id, sequence=window * 2,
            uptime_ms=(window + 1) * 600_000,
            observed_at=None if window == 8 else cutoff + timedelta(minutes=10 * window),
            time_quality="unknown" if window == 8 else "estimated" if window else "synchronized",
            temperature_last_c=temperature, temperature_min_c=temperature,
            temperature_max_c=temperature, valid_samples=0 if fault else 10,
            sensor_status="FAULT" if fault else "OK", power_source="MAIN_POWER",
        )

    with TemporaryDirectory(prefix="farmacia-outage-") as directory:
        api = LocalAPI(Path(directory))
        status_path = f"/api/v2/devices/{device_id}/status"
        history_path = f"/api/v2/records?device_id={device_id}&limit=500"
        heartbeat = Heartbeat(device_id=device_id, boot_id=boot_id, uptime_ms=600_000,
                              buffered_records=0, sensor_status="OK", power_source="MAIN_POWER")
        with api.running():
            api.request("/api/v2/heartbeat", heartbeat)
            before = api.request(status_path)[1]["last_heartbeat"]
            contact_expires = monotonic() + 1
            check(api.receive(summary(0)) == "stored", "El resumen inicial no quedó guardado")

        queue.append(summary(1))
        try:
            queue.send_one(api)
        except HTTPError:
            raise
        except URLError as error:
            if not isinstance(error.reason, ConnectionRefusedError):
                raise
        else:
            raise AssertionError("La API respondió durante la caída")
        check(len(queue.records) == 1, "Cambió el tamaño de la cola durante el corte")
        transitions = {20: "sensor_fault", 21: "sensor_recovered"}
        for window in range(2, 151):
            queue.append(summary(window, fault=window == 21))
            if window in transitions:
                queue.append(Event(
                    device_id=device_id, boot_id=boot_id, sequence=window * 2 + 1,
                    uptime_ms=(window + 1) * 600_000 + 1,
                    observed_at=cutoff + timedelta(minutes=window * 10, milliseconds=1),
                    time_quality="estimated", event_type=transitions[window],
                ))
        queue.report_loss(Event(
            device_id=device_id, boot_id=boot_id, sequence=303, uptime_ms=91_200_001,
            observed_at=latest + timedelta(milliseconds=1), time_quality="estimated",
            event_type="records_lost", lost_count=queue.lost_count,
        ))
        retained = sum(isinstance(record, Summary) for record in queue.records)
        queued = len(queue.records)
        sleep(max(0, contact_expires - monotonic()))
        with api.running():
            previous_contact = api.request(status_path)[1]
            check(previous_contact["last_heartbeat"] == before, "Se perdió el último contacto al reiniciar")
            check(previous_contact["state"] == "stale", "El contacto no venció durante el corte")
            check(api.receive(summary(151)) == "stored", "El resumen reciente no quedó guardado")
            check(api.request(status_path)[1]["state"] == "stale", "Un resumen modificó el estado del contacto")
            heartbeat.uptime_ms = 91_200_000
            heartbeat.buffered_records = len(queue.records)
            api.request("/api/v2/heartbeat", heartbeat)
            contact = api.request(status_path)[1]
            check(contact["state"] == "recent", "No se recuperó el estado de contacto reciente")
            check(contact["last_heartbeat"]["buffered_records"] == queued,
                  "El último contacto no refleja la cola pendiente")
            queue.send_one(api, ack_received=False)
            check(len(queue.records) == queued, "Se retiró un registro sin confirmación")
            check(queue.send_one(api) == "duplicate", "El reenvío no se reconoció como duplicado")
            while queue.records:
                check(queue.send_one(api) == "stored", "Falló la entrega de la cola")
            heartbeat.uptime_ms += 1_000
            heartbeat.buffered_records = 0
            api.request("/api/v2/heartbeat", heartbeat)
            check(api.request(status_path)[1]["last_heartbeat"]["buffered_records"] == 0,
                  "El último contacto no refleja la cola vacía")
            _, history = api.request(f"{history_path}&time_basis=received")
            records = [item["record"] for item in history["items"]]
            check(retained == 144 and len(records) == 149, "Recuento de registros inesperado")
            check({record["sequence"] for record in records} == {0, 302, 303, 41, 43, *range(14, 301, 2)},
                  "Las secuencias no coinciden con los registros esperados")
            events = {record["event_type"]: record for record in records if record["type"] == "event"}
            check(events.keys() == {"sensor_fault", "sensor_recovered", "records_lost"},
                  "Faltan eventos")
            check(events["records_lost"]["lost_count"] == queue.lost_count == 6,
                  "El aviso no refleja las pérdidas")
            summaries = {record["sequence"]: record for record in records if record["type"] == "temperature_summary"}
            check(summaries[42]["valid_samples"] == 0, "La ventana del fallo tiene muestras válidas")
            check(summaries[16]["observed_at"] is None, "Cambió la hora desconocida")
            for basis, expected in (("observed", 302), ("received", 300)):
                page = api.request(
                    f"{history_path}&time_basis={basis}&record_type=temperature_summary",
                )[1]
                check(page["items"][0]["record"]["sequence"] == expected,
                      f"Orden inesperado para la base de tiempo {basis}")
                check(len(page["items"]) == retained + (1 if basis == "observed" else 2),
                      f"Recuento inesperado para la base de tiempo {basis}")
    return {"offline_minutes": 1500, "retained_summaries": retained, "lost_records": queue.lost_count,
            "stored_records": len(records)}


def check(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


if __name__ == "__main__":
    print(json.dumps(simulate(), indent=2))

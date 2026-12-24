# Contrato experimental v2 y simulación

Este contrato es independiente de `POST /api/telemetry`: se reciben registros en
`POST /api/v2/records` y heartbeats en `POST /api/v2/heartbeat`, sin conectar al firmware. Los modelos
ejecutables están en `server/app/contract_v2.py` y la simulación en
`server/app/contract_simulation.py`. No es apto para uso sanitario real.

Cada mensaje incluye `schema_version: 2`, `type`, `device_id`, un `boot_id` UUID
único por arranque y `uptime_ms` monotónico de 64 bits desde ese arranque. El tiempo
se envía en UTC con `Z` o `+00:00`. Los resúmenes y eventos incluyen `sequence`,
`observed_at` y `time_quality` (`synchronized`, `estimated`, `unknown`). Si la hora
es desconocida se envía `observed_at: null`. La fecha de recepción pertenece al
servidor y no sustituye la fecha de medición.

Los envíos (`POST`) requieren el encabezado `X-API-Key` con el valor de
`DEVICE_API_KEY`. Responden 401 si falta o no coincide y 503 si el servidor no tiene
clave configurada; en ambos casos el dispositivo conserva el registro en la cola.
Las consultas (`GET`) no requieren clave.

## Mensajes

Cada diez minutos se emite un resumen. El instante es el final de la ventana;
temperaturas son lecturas calibradas y `valid_samples` cuenta muestras válidas.
Si no hay ninguna, las tres temperaturas son `null`; una falla de sensor no debe
interpretarse como una temperatura fuera de rango.

```json
{"schema_version":2,"type":"temperature_summary","device_id":"ESP32_FARMACIA_01",
 "boot_id":"d1a678a8-693b-4ec2-9210-f4536743de35","sequence":1,"uptime_ms":600000,
 "observed_at":"2026-10-26T15:10:00Z","time_quality":"synchronized",
 "temperature_last_c":4.2,"temperature_min_c":3.8,"temperature_max_c":4.7,
 "valid_samples":10,"sensor_status":"OK","power_source":"MAIN_POWER"}
```

Un evento se emite inmediatamente al cambiar estado de sensor, temperatura o fuente;
`records_lost` informa la cantidad acumulada de registros reemplazados.

```json
{"schema_version":2,"type":"event","device_id":"ESP32_FARMACIA_01",
 "boot_id":"d1a678a8-693b-4ec2-9210-f4536743de35","sequence":2,"uptime_ms":720000,
 "observed_at":null,"time_quality":"unknown","event_type":"sensor_fault",
 "temperature_c":null,"power_source":"BATTERY","lost_count":null}
```

El heartbeat se envía cada minuto cuando hay conexión, sin ocupar la cola histórica:

```json
{"schema_version":2,"type":"heartbeat","device_id":"ESP32_FARMACIA_01",
 "boot_id":"d1a678a8-693b-4ec2-9210-f4536743de35","uptime_ms":780000,
 "buffered_records":2,"sensor_status":"FAULT","power_source":"BATTERY"}
```

La respuesta del heartbeat contiene `server_time` UTC y `time_quality` igual a
`synchronized` o `unknown`. Por ahora siempre devuelve `null` y `unknown`: aún no
hay comprobación de sincronización.

El servidor conserva un último heartbeat por dispositivo. Consultar
`GET /api/v2/devices/{device_id}/status` para obtener `device_id`, `state`,
`timeout_seconds` y `last_heartbeat`. Este último incluye `received_at`
(UTC del servidor), `boot_id`, `sensor_status`, `power_source` y
`buffered_records`. Un dispositivo sin heartbeat tiene estado `never_seen`
y `last_heartbeat: null`. El estado es `recent` cuando el último heartbeat
tiene una antigüedad entre cero y el umbral configurado, excluido el umbral
(600 segundos por defecto). Fuera de ese intervalo es `stale`.
El historial incluye resúmenes y eventos. El estado de contacto se actualiza
exclusivamente mediante heartbeats.

## Alarmas

`GET /api/v2/alarms?device_id=ESP32_SIMULADO` devuelve las alarmas de los últimos
30 días (por recepción), primero las activas. Cada una tiene `type`, `started` y
`ended` (`null` si sigue activa), con `observed_at` (nulo si la hora es desconocida)
y `received_at`.

- `temperature_out_of_range`: la última lectura de resúmenes consecutivos quedó
  fuera de `TEMPERATURE_MIN_C`–`TEMPERATURE_MAX_C` durante `OUT_OF_RANGE_MINUTES`
  (20 por defecto: dos resúmenes). Termina con el primer resumen dentro del rango;
  un resumen sin muestras válidas no la termina.
- `sensor_fault`: empieza con un evento o resumen de falla y termina con uno correcto.
- `contact_lost`: pasó `HEARTBEAT_TIMEOUT_SECONDS` sin heartbeat. También aparece si
  el servidor estuvo apagado, porque en ese lapso no pudo recibir ninguno.

Temperatura y sensor se calculan al consultar, ordenando por arranque y secuencia: los
registros entregados tarde corrigen las alarmas, y cambiar los umbrales recalcula las
anteriores. Todavía no se envían avisos: hay que mirar el panel.

## Entrega y tiempo

La clave `(device_id, boot_id, sequence)` identifica un registro. La simulación
responde `stored` para inserción nueva, `duplicate` para contenido idéntico y
`conflict` para la misma clave con contenido diferente. Solo `stored` y `duplicate`
permiten retirar un registro después de recibir la confirmación. Si se pierde la
confirmación se reintenta; el conflicto queda pendiente para diagnóstico.
La API responde HTTP 201 para `stored`, 200 para `duplicate` y 409 para conflicto.
Cada registro se confirma después de persistirse en SQLite. Se mantiene la tabla
anterior y se agrega una tabla v2 separada; no se borran ni migran datos anteriores.

La cola simulada reserva 144 posiciones para resúmenes de 24 horas y 16 para eventos.
Un exceso de eventos reemplaza únicamente los eventos más antiguos y no desplaza
los resúmenes. Cuando se llena cada sección, reemplaza su registro más antiguo e
incrementa un contador acumulativo. El aviso de pérdida se encola cuando haya
espacio; si continúan pérdidas, se comunica un nuevo valor acumulado. No se borra
el contador en la simulación. El diseño físico y la durabilidad requieren pruebas.

Solo se estima una hora con un ancla UTC confiable del mismo arranque y posterior
al registro. Si falta ancla o hay un reinicio, se conserva `unknown`: nunca se
generan mediciones durante un apagado. Los detalles de incertidumbre y resincronización
del reloj deberán definirse antes de implementar el sistema real.

## Prueba manual

### Historial v2

`GET /api/v2/records?device_id=ESP32_SIMULADO` consulta por fecha de medición,
del más reciente al más antiguo (desempate por ID descendente). Excluye horas
desconocidas. Para incluirlas, usar `time_basis=received`; la fecha de recepción
nunca se transforma en fecha de medición.

Parámetros opcionales: `record_type=temperature_summary|event`, `start` incluido,
`end` excluido (ambos con zona horaria, normalizados a UTC), `limit` entre 1 y 500
(predeterminado 100) y `offset` no negativo (predeterminado 0).
La respuesta contiene `items` con `id`, `received_at` y `record` completo, además
de `next_offset` (nulo al terminar). Para continuar, repetir filtros y usar ese
desplazamiento. Nuevas inserciones entre páginas pueden desplazar resultados.

Ejemplo para datos offline sin hora:
`GET /api/v2/records?device_id=ESP32_SIMULADO&time_basis=received&limit=10`.
Ejemplo por medición: `GET /api/v2/records?device_id=ESP32_FARMACIA_01&start=2026-11-12T00:00:00Z&end=2026-11-13T00:00:00Z`.

#### Exportación CSV

`GET /api/v2/records.csv` devuelve todo el período de una vez (sin `limit` ni `offset`)
con los mismos filtros: `device_id`, `record_type` (obligatorio), `time_basis`, `start`
y `end`. Está pensado para abrirse con doble clic en Excel en español: separador `;`,
coma decimal (`4,25`), UTF-8 con BOM, saltos de línea `\r\n` y celdas vacías para los
valores nulos. Las fechas salen como `AAAA-MM-DD HH:MM:SS` en hora Argentina
(`America/Argentina/Buenos_Aires`); si la hora de medición es desconocida, la celda queda
vacía y la calidad de hora dice "desconocida". El archivo se descarga como
`<device>_<tipo>_<AAAAMMDD-HHMM>.csv`.

Ejemplo:
`curl -o mediciones.csv "http://127.0.0.1:8000/api/v2/records.csv?device_id=ESP32_SIMULADO&record_type=temperature_summary&start=2026-11-12T00:00:00-03:00&end=2026-11-13T00:00:00-03:00"`.

Desde `server`, con el entorno virtual instalado: ejecutar `uvicorn app.main:app`
y en otra terminal ejecutar `python -m app.simulate_esp32`. El simulador envía un
resumen y lo reintenta: el resultado esperado es HTTP 201 y luego HTTP 200 con el
mismo ID. El sistema todavía no tiene autenticación: usar solo en red aislada de prueba.

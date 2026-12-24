# Farmacia Cold Chain Monitor

Sistema IoT para monitorear 24/7 la cadena de frío de vacunas y medicamentos
(2–8 °C). El proyecto separa el firmware de adquisición (ESP32) del servidor
local y las alarmas (Raspberry Pi), para que una caída de red no haga perder
mediciones.

## Estado

Base de proyecto inicial. Todavía no se asumieron pines, credenciales ni
topología eléctrica: esas decisiones se concentran en archivos de configuración
para evitar que queden embebidas en el código.

## Estructura

- `firmware/`: ESP32 con PlatformIO/Arduino.
- `server/`: API FastAPI, SQLite y tareas de alarma.
- `docs/`: contratos, arquitectura y decisiones de ingeniería.
- `infra/`: servicios systemd para la Raspberry Pi.
- `.github/`: CI y plantillas para el flujo de GitHub.

## Inicio rápido para desarrollo

Requiere Python 3.11+ para el servidor, Node.js 20+ para las pruebas del
panel y PlatformIO Core para el firmware.

```bash
python -m venv .venv
cd server
test -f .env || cp .env.example .env
../.venv/bin/python -m pip install -e '.[dev]'
../.venv/bin/python -m uvicorn app.main:app --reload
```

En otra terminal, desde la raíz del repositorio, ejecutar las pruebas del
servidor con el mismo entorno virtual.

```bash
cd server
../.venv/bin/ruff check .
../.venv/bin/pytest
node --test tests/test_panel_js.cjs
```

Para compilar el firmware, usar otra terminal desde la raíz del repositorio.

```bash
cd firmware
pio run
```

La API queda disponible en `http://127.0.0.1:8000/docs`. No publicar
credenciales, tokens de Telegram ni archivos `.env`.

El panel local está en `http://127.0.0.1:8000/`. Ingresar el ID de dispositivo
(por ejemplo `ESP32_SIMULADO`) y pulsar Consultar. Para cargar una lectura de
prueba, completar `DEVICE_API_KEY` en `server/.env`, reiniciar el servidor y
ejecutar `../.venv/bin/python -m app.simulate_esp32` desde `server/`.
El simulador crea datos sin hora de medición. Seleccionar «Hora de recepción»
para verlos en el historial. Las tarjetas muestran la medición fechada más
reciente, su antigüedad y su calidad de hora. Si todas las horas de medición
son desconocidas, muestran el último resumen recibido con esa indicación.
El panel muestra la última recepción de un resumen y el estado del último
heartbeat por separado. El contacto se considera reciente durante diez
minutos por defecto.
La sección Alarmas muestra temperatura fuera de rango (20 minutos por defecto),
fallas del sensor y falta de contacto; todavía no envía avisos.
El panel consulta cada 30 segundos y permite cargar más mediciones y eventos.
Los campos Desde y Hasta filtran por período y permiten descargar mediciones o
eventos en CSV para Excel (hora Argentina).
No requiere recursos externos de Internet. Los límites visuales 2–8 °C son una
referencia fija para este prototipo, no un motor de alarmas configurable.

La [guía de simulación de un corte](docs/outage-simulation.md) describe el
ensayo local con una base temporal. La [guía de despliegue en
Raspberry Pi](docs/deployment-raspberry-pi.md) incluye la instalación y
la restauración de SQLite.

## Publicar en GitHub

Cuando el repositorio local esté inicializado y exista uno vacío en GitHub:

```bash
git remote add origin git@github.com:ORG_O_USUARIO/farmacia-cold-chain-monitor.git
git branch -M main
git add .
git commit -m "chore: initial project scaffold"
git push -u origin main
```

Ver [docs/architecture.md](docs/architecture.md) antes de fijar hardware o
ampliar el protocolo.

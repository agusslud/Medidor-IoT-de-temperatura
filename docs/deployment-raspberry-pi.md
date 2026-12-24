# Despliegue inicial en Raspberry Pi

## Instalar cuando esté disponible la Raspberry

La prueba local usa la misma aplicación y el mismo formato SQLite. Los pasos
en la Raspberry requieren Python 3.11 o posterior con `venv`, SQLite y systemd.
El servicio escucha en el puerto 8000 de la red local.

Clonar el repositorio en `/opt/farmacia-cold-chain-monitor` con la versión que
pasó las pruebas y ejecutar estos comandos desde esa carpeta.

```bash
sudo useradd --system --user-group --no-create-home farmacia
sudo python3 -m venv .venv
sudo .venv/bin/python -m pip install ./server

sudo install -m 600 server/.env.example /etc/farmacia-monitor.env
sudoedit /etc/farmacia-monitor.env
```

Fijar `DATABASE_PATH=/var/lib/farmacia-monitor/farmacia.db` en el archivo de
entorno. systemd crea ese directorio con propietario `farmacia` y modo `0700`.
Generar la clave del dispositivo con
`python3 -c "import secrets; print(secrets.token_hex(32))"` y guardarla en
`DEVICE_API_KEY` en ese archivo y en `firmware/include/config.h`.

```bash
sudo install -m 644 infra/systemd/farmacia-monitoreo.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now farmacia-monitoreo.service
curl --fail http://127.0.0.1:8000/health
sudo journalctl -u farmacia-monitoreo.service -n 30
```

En el primer arranque de la Raspberry, abrir el panel, enviar un resumen
simulado, reiniciar la Raspberry y verificar que el servicio vuelva a arrancar
y que el resumen todavía aparezca. Comprobar con `stat` que la base pertenezca
a `farmacia` y quede bajo el directorio restringido del servicio.

## Acceso desde la red de la farmacia

El panel y los CSV no piden usuario: puede verlos cualquiera conectado a la red
local. Solo el ESP32, con su clave, puede enviar datos.

- No abrir ni redirigir el puerto 8000 en el router.
- Usar un Wi-Fi con contraseña (WPA2 o WPA3) que no se comparta con clientes. Si
  hay una red de invitados, verificar que desde ella no se pueda abrir el panel.
- Reservar una IP fija para la Raspberry en el router y abrir
  `http://IP_DE_LA_RASPBERRY:8000/` desde un equipo conectado al Wi-Fi.
- El servicio systemd rechaza además las direcciones que no son de redes privadas.
  Al instalar, comprobar que el panel no abra desde un celular con datos móviles.

La clave viaja por HTTP sin cifrado propio: la protege el cifrado del Wi-Fi.

## Copia de SQLite

Usar `.backup` para obtener una copia consistente con el servidor en marcha.
Elegir un nombre de destino nuevo para conservar las copias previas.

```bash
sudo install -d -m 700 /var/backups/farmacia-monitor
sudo sqlite3 -readonly /var/lib/farmacia-monitor/farmacia.db \
  '.backup /var/backups/farmacia-monitor/farmacia-001.db'
sudo sqlite3 -readonly /var/backups/farmacia-monitor/farmacia-001.db 'PRAGMA integrity_check;'
```

El resultado esperado de la verificación es `ok`. Para probar una copia,
instalarla en una base separada y consultar el mismo dispositivo antes y
después de la restauración. La configuración de la instancia principal
permanece apuntando a su base.

## Ensayo en la computadora de desarrollo

Guardar el bloque como script y ejecutarlo con Bash desde la raíz del
repositorio. Requiere los puertos 18080 y 18081 libres y systemd de usuario
disponible. El ensayo instala el paquete del servidor en un entorno virtual
nuevo y utiliza rutas temporales independientes.

```bash
set -eu
trial_dir=$(mktemp -d)
trial_unit="farmacia-ensayo-$$"
trap 'systemctl --user stop "$trial_unit" "$trial_unit-restaurado"' EXIT
python3 -m venv "$trial_dir/venv"
cp -r server/app server/pyproject.toml "$trial_dir/"
"$trial_dir/venv/bin/python" -m pip install "$trial_dir"
install -d -m 700 "$trial_dir/state" "$trial_dir/restored"
export DEVICE_API_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
printf 'DATABASE_PATH=%s/state/farmacia.db\nDEVICE_API_KEY=%s\n' \
  "$trial_dir" "$DEVICE_API_KEY" > "$trial_dir/server.env"
chmod 600 "$trial_dir/server.env"

systemd-run --user --collect --unit="$trial_unit" \
  --property="EnvironmentFile=$trial_dir/server.env" \
  --property=UMask=0077 --property=Restart=always --property=RestartSec=1 \
  "$trial_dir/venv/bin/uvicorn" app.main:app --host 127.0.0.1 --port 18080
curl --fail --retry 5 --retry-connrefused http://127.0.0.1:18080/health
curl --fail --silent http://127.0.0.1:18080/ -o "$trial_dir/panel.html"
curl --fail --silent http://127.0.0.1:18080/static/panel.js -o /dev/null
curl --fail --silent http://127.0.0.1:18080/static/panel.css -o /dev/null
"$trial_dir/venv/bin/python" -m app.simulate_esp32 --url http://127.0.0.1:18080
history_url='/api/v2/records?device_id=ESP32_SIMULADO&time_basis=received'
curl --fail --silent "http://127.0.0.1:18080$history_url" > "$trial_dir/antes.json"
stat -c '%a %n' "$trial_dir/state" "$trial_dir/state/farmacia.db"

systemctl --user kill --signal=SIGKILL "$trial_unit"
sleep 2
systemctl --user show "$trial_unit" -p NRestarts
curl --fail --retry 5 --retry-connrefused --silent \
  "http://127.0.0.1:18080$history_url" > "$trial_dir/reinicio.json"
cmp "$trial_dir/antes.json" "$trial_dir/reinicio.json"

sqlite3 -readonly "$trial_dir/state/farmacia.db" ".backup '$trial_dir/backup.db'"
sqlite3 -readonly "$trial_dir/backup.db" 'PRAGMA integrity_check;'
install -m 600 "$trial_dir/backup.db" "$trial_dir/restored/farmacia.db"
systemd-run --user --collect --unit="$trial_unit-restaurado" \
  --setenv="DATABASE_PATH=$trial_dir/restored/farmacia.db" \
  --property=UMask=0077 \
  "$trial_dir/venv/bin/uvicorn" app.main:app --host 127.0.0.1 --port 18081
curl --fail --retry 5 --retry-connrefused --silent \
  "http://127.0.0.1:18081$history_url" > "$trial_dir/restaurado.json"
cmp "$trial_dir/antes.json" "$trial_dir/restaurado.json"
systemctl --user stop "$trial_unit" "$trial_unit-restaurado"
trap - EXIT
```

Verificar que el simulador indique una única fila insertada con respuestas 201
y 200 para el mismo ID, que `NRestarts` aumente, que la base tenga modo `600`,
que la integridad devuelva `ok` y que ambas comparaciones terminen sin
diferencias. Los archivos del ensayo quedan en `$trial_dir` para inspección.

No se incluye todavía una tarea que actualice paquetes automáticamente. Para un equipo de
cadena de frío, las actualizaciones deben probarse y aprobarse antes de llegar a producción.

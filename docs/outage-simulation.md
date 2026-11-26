# Ensayo de corte y reconexión

Con el entorno virtual del servidor activo, ejecutar desde `server/`.

```bash
python -m app.simulate_outage
```

El ensayo para Linux inicia un Uvicorn temporal en loopback con un puerto libre
y SQLite propio. Envía un heartbeat y un resumen, detiene el proceso y verifica
que el intento de entrega durante el corte deja el registro en la cola. Avanza
25 horas simuladas, con fallo y recuperación del sensor, y reinicia la API
en la misma base. El umbral de contacto se reduce a un segundo en el servidor
temporal para comprobar que vence y se recupera con el primer heartbeat.
El ensayo ignora
una confirmación de almacenamiento y exige que el reenvío se reconozca como
duplicado. Verifica además el orden por medición y recepción, la separación de
horas desconocidas y el recuento de pérdidas.

El resultado esperado es 144 resúmenes conservados de los 150 generados
durante el corte y seis reemplazados. La base del ensayo termina con 149
registros, incluidos tres eventos y los dos resúmenes enviados en línea.
El proceso y la base temporal se cierran al finalizar.

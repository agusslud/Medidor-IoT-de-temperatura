#pragma once

// Copiar como config.h y ajustar exclusivamente cuando el hardware esté definido.
// config.h está ignorado por Git. No poner credenciales reales en este ejemplo.
#define WIFI_SSID "CHANGE_ME"
#define WIFI_PASSWORD "CHANGE_ME"
#define API_BASE_URL "http://192.168.1.10:8000"
// Misma clave que DEVICE_API_KEY en el servidor; se envía en el encabezado X-API-Key.
#define DEVICE_API_KEY "CHANGE_ME"
#define DS18B20_PIN 4
#define SAMPLE_INTERVAL_MS 60000UL
#define MAX_FLUSH_PER_CYCLE 10

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const test = require("node:test");
const {runInNewContext} = require("node:vm");

const script = readFileSync(join(__dirname, "../app/static/panel.js"), "utf8");

async function renderPanel({observed, received, lastHeartbeat = null}) {
  const elements = new Map();
  const createElement = () => ({append() {}, replaceChildren() {}, addEventListener() {}});
  const getElementById = id => {
    if (!elements.has(id)) elements.set(id, createElement());
    return elements.get(id);
  };
  getElementById("device").value = "sim-1";
  getElementById("basis").value = "received";
  await runInNewContext(script, {
    document: {getElementById, createElement},
    setInterval() {},
    URLSearchParams,
    async fetch(path) {
      const url = new URL(path, "http://localhost");
      if (url.pathname === "/api/v2/devices/sim-1/status") {
        return {ok: true, json: async () => ({
          last_heartbeat: lastHeartbeat,
          state: lastHeartbeat ? "recent" : "never_seen",
          timeout_seconds: 600,
        })};
      }
      assert.equal(url.pathname, "/api/v2/records");
      const type = url.searchParams.get("record_type");
      const basis = url.searchParams.get("time_basis");
      const items = type === "event" ? [] : basis === "observed" ? observed : received;
      return {ok: true, json: async () => ({items, next_offset: null})};
    },
  });
  assert.match(getElementById("notice").textContent, /^Consulta actualizada/);
  return id => getElementById(id).textContent;
}

function summary(observedAt, receivedAt, temperature) {
  return {
    received_at: receivedAt,
    record: {
      observed_at: observedAt,
      time_quality: observedAt ? "synchronized" : "unknown",
      temperature_last_c: temperature,
      temperature_min_c: temperature,
      temperature_max_c: temperature,
      valid_samples: temperature === null ? 0 : 10,
      sensor_status: temperature === null ? "FAULT" : "OK",
      power_source: "BATTERY",
    },
  };
}

test("late delivery updates reception separately from the latest measurement", async () => {
  const current = summary("2026-11-12T12:00:00Z", "2026-11-12T12:01:00Z", 4.2);
  const delayed = summary("2026-11-11T12:00:00Z", "2026-11-12T12:02:00Z", 8.3);
  const text = await renderPanel({observed: [current], received: [delayed, current]});
  assert.equal(text("temperature"), "4.20 °C");
  assert.equal(text("temperature-title"), "Última medición");
  assert.equal(text("latest-reception"),
    `Último resumen recibido el ${new Date(delayed.received_at).toLocaleString()}`);
  assert.equal(text("contact-state"), "Sin contacto registrado");
});

test("unknown measurement time and unsafe buffer counts are labeled", async () => {
  const received = summary(null, "2026-11-12T12:02:00Z", null);
  const text = await renderPanel({
    observed: [],
    received: [received],
    lastHeartbeat: {
      received_at: received.received_at,
      buffered_records: 2 ** 64,
      sensor_status: "FAULT",
      power_source: "BATTERY",
    },
  });
  assert.equal(text("temperature-title"), "Último resumen recibido · hora de medición desconocida");
  assert.equal(text("range"), "Sin lectura válida");
  assert.equal(text("contact-state"), "Contacto reciente");
  assert.match(text("contact-details"), /Registros pendientes: más de /);
});

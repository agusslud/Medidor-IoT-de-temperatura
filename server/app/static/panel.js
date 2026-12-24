"use strict";
const $ = id => document.getElementById(id);
const quality = {synchronized:"Sincronizada", estimated:"Estimada", unknown:"Desconocida"};
const labels = {sensor_fault:"Falla de sensor", sensor_recovered:"Sensor recuperado", temperature_out_of_range:"Fuera de rango", temperature_in_range:"Retorno al rango", power_changed:"Cambio de alimentación", records_lost:"Pérdida de registros"};
const alarmLabels = {temperature_out_of_range:"Temperatura fuera de rango", sensor_fault:"Falla de sensor", contact_lost:"Equipo sin contacto"};
const sensor = {OK:"Correcto", FAULT:"Falla"};
const power = {MAIN_POWER:"Red eléctrica", BATTERY:"Batería", UNKNOWN:"Desconocida"};
const temp = value => value == null ? "—" : `${value.toFixed(2)} °C`;
const date = value => value ? new Date(value).toLocaleString() : "Desconocida";
let busy = false;
let current = null;
let offsets = {history:null, events:null};
async function fetchJson(url) {
  const response = await fetch(url, {cache:"no-store"});
  if (!response.ok) throw new Error(`El servidor respondió HTTP ${response.status}`);
  return response.json();
}
function period() {
  // Dates are local to the browser; "end" is exclusive, so it is the start of the next day.
  const params = {}, start=$("start").value, end=$("end").value;
  if (start) params.start = new Date(`${start}T00:00:00`).toISOString();
  if (end) {
    const next = new Date(`${end}T00:00:00`);
    next.setDate(next.getDate()+1);
    params.end = next.toISOString();
  }
  if (start && end && start > end) throw new Error("\"Desde\" no puede ser posterior a \"Hasta\".");
  return params;
}
function fetchPage(device, basis, type, offset=0, limit=50) {
  const params = new URLSearchParams({device_id:device,time_basis:basis,record_type:type,offset,limit,...period()});
  return fetchJson(`/api/v2/records?${params}`);
}
function setDownloads(device, basis) {
  for (const [id, type] of [["download-history","temperature_summary"],["download-events","event"]]) {
    const params = new URLSearchParams({device_id:device,time_basis:basis,record_type:type,...period()});
    $(id).href = `/api/v2/records.csv?${params}`;
  }
}
function fetchStatus(device) {
  // Keep dot-only identifiers from being normalized as URL path segments.
  const separator = device === "." || device === ".." ? "%2F" : "/";
  return fetchJson(`/api/v2/devices/${encodeURIComponent(device)}${separator}status`);
}
function rows(target, items, kind, append=false) {
  if (!append) $(target).replaceChildren();
  if (!items.length && !append) {
    const tr=document.createElement("tr"), td=document.createElement("td");
    td.colSpan=kind==="history" ? 6 : 4; td.textContent="No hay registros para esta consulta.";
    tr.append(td); $(target).append(tr);
  }
  for (const item of items) {
    const r=item.record, tr=document.createElement("tr");
    const values=kind==="history"
      ? [date(r.observed_at),date(item.received_at),temp(r.temperature_last_c),`${temp(r.temperature_min_c)} / ${temp(r.temperature_max_c)}`,r.valid_samples,quality[r.time_quality]]
      : [date(r.observed_at),date(item.received_at),labels[r.event_type] || r.event_type,r.lost_count != null ? `${r.lost_count} registros perdidos` : `${temp(r.temperature_c)} · ${r.power_source}`];
    for (const value of values) {const td=document.createElement("td");td.textContent=value;tr.append(td);}
    $(target).append(tr);
  }
}
function card(measured, latestReception) {
  const item = measured ?? latestReception;
  const r=item?.record;
  $("temperature-title").textContent = r && !r.observed_at
    ? "Último resumen recibido · hora de medición desconocida"
    : "Última medición";
  $("temperature").textContent=temp(r?.temperature_last_c);
  $("extremes").textContent=r ? `${temp(r.temperature_min_c)} / ${temp(r.temperature_max_c)}` : "— / —";
  $("samples").textContent=r ? `${r.valid_samples} muestras válidas del período` : "Sin resumen";
  const outside=r?.temperature_last_c != null && (r.temperature_last_c<2 || r.temperature_last_c>8);
  $("range").textContent=r?.temperature_last_c == null ? "Sin lectura válida" : outside ? "Lectura fuera de 2–8 °C" : "Lectura dentro de 2–8 °C";
  $("range").className=outside ? "warning" : "";
  const minutes=r?.observed_at ? (Date.now()-Date.parse(r.observed_at))/60000 : null;
  $("age").textContent=minutes==null ? "Desconocida" : minutes<0 ? "Fecha futura" : `${Math.floor(minutes)} min`;
  $("age").className="value small" + (minutes!=null && (minutes>15 || minutes<0) ? " warning" : "");
  $("quality").textContent=r ? `Hora: ${quality[r.time_quality]}` : "Sin datos";
  $("details").textContent=r ? `Medición: ${date(r.observed_at)} · Recibida: ${date(item.received_at)} · Sensor: ${sensor[r.sensor_status]} · Alimentación: ${power[r.power_source]}` : "No hay resúmenes para este dispositivo.";
  $("latest-reception").textContent=latestReception
    ? `Último resumen recibido el ${date(latestReception.received_at)}`
    : "";
}
function showContact(status) {
  const last = status?.last_heartbeat;
  const heading = $("contact-state");
  if (!last) {
    heading.textContent = status ? "Sin contacto registrado" : "Estado sin consultar";
    heading.className = "";
    $("contact-details").textContent = "";
    return;
  }
  const recent = status.state === "recent";
  const threshold = status.timeout_seconds % 60 === 0
    ? `${status.timeout_seconds / 60} min`
    : `${status.timeout_seconds} s`;
  heading.textContent = recent ? "Contacto reciente" : `Sin contacto reciente · umbral de ${threshold}`;
  heading.className = recent ? "good" : "warning";
  const pending = Number.isSafeInteger(last.buffered_records)
    ? last.buffered_records
    : `más de ${Number.MAX_SAFE_INTEGER.toLocaleString()}`;
  $("contact-details").textContent = `Último heartbeat: ${date(last.received_at)} · Sensor: ${sensor[last.sensor_status]} · Alimentación: ${power[last.power_source]} · Registros pendientes: ${pending}`;
}
function showAlarms(alarms) {
  const active = alarms?.filter(alarm => !alarm.ended).length;
  $("alarms-state").textContent = !alarms ? "Estado sin consultar"
    : active ? `Alarmas activas: ${active}` : "Sin alarmas activas";
  $("alarms-state").className = !alarms ? "" : active ? "warning" : "good";
  $("alarms").replaceChildren();
  const moment = value => value.observed_at
    ? date(value.observed_at)
    : `Hora desconocida (recibido ${date(value.received_at)})`;
  for (const alarm of alarms ?? []) {
    const tr = document.createElement("tr");
    if (!alarm.ended) tr.className = "warning";
    for (const value of [alarmLabels[alarm.type], moment(alarm.started), alarm.ended ? moment(alarm.ended) : "Activa"]) {
      const td = document.createElement("td"); td.textContent = value; tr.append(td);
    }
    $("alarms").append(tr);
  }
}
async function load(kind=null) {
  if (busy) return;
  const device=$("device").value.trim(), basis=$("basis").value;
  if (!device) {$("notice").textContent="Ingresá el ID del dispositivo.";return;}
  const range=`${$("start").value}|${$("end").value}`;
  if (kind && (current?.device!==device || current?.basis!==basis || current?.range!==range)) kind=null;
  busy=true; $("refresh").disabled=true;
  $("notice").className=""; $("notice").textContent="Consultando…";
  try {
    setDownloads(device, basis);
    if (kind) {
      const page=await fetchPage(device,basis,kind==="history" ? "temperature_summary" : "event",offsets[kind]);
      rows(kind,page.items,kind,true); offsets[kind]=page.next_offset;
    } else {
      card(null, null);
      showContact(null);
      showAlarms(null);
      rows("history",[],"history");rows("events",[],"events");
      offsets={history:null,events:null};
      const summariesPage = fetchPage(device, basis, "temperature_summary");
      const [summaries, events, measured, received, status, alarms] = await Promise.all([
        summariesPage,
        fetchPage(device, basis, "event"),
        basis === "observed" ? summariesPage : fetchPage(device, "observed", "temperature_summary", 0, 1),
        basis === "received" ? summariesPage : fetchPage(device, "received", "temperature_summary", 0, 1),
        fetchStatus(device),
        fetchJson(`/api/v2/alarms?${new URLSearchParams({device_id:device})}`),
      ]);
      rows("history",summaries.items,"history");
      rows("events",events.items,"events");
      card(measured.items[0], received.items[0]);
      showContact(status);
      showAlarms(alarms);
      offsets={history:summaries.next_offset,events:events.next_offset}; current={device,basis,range};
    }
    $("notice").textContent=`Consulta actualizada a las ${new Date().toLocaleTimeString()}.`;
  } catch(error) {$("notice").className="error";$("notice").textContent=`No se pudieron actualizar los datos: ${error.message}`;}
  finally {busy=false;$("refresh").disabled=false;for(const key of ["history","events"]) $("more-"+key).hidden=offsets[key]==null;}
}
$("filters").addEventListener("submit",event=>{event.preventDefault();load();});
for(const key of ["history","events"]) $("more-"+key).addEventListener("click",()=>load(key));
setInterval(()=>{if(!document.hidden && ![$("device"),$("start"),$("end")].includes(document.activeElement)) load();},30000);
load();

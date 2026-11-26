"use strict";
const $ = id => document.getElementById(id);
const quality = {synchronized:"Sincronizada", estimated:"Estimada", unknown:"Desconocida"};
const labels = {sensor_fault:"Falla de sensor", sensor_recovered:"Sensor recuperado", temperature_out_of_range:"Fuera de rango", temperature_in_range:"Retorno al rango", power_changed:"Cambio de alimentación", records_lost:"Pérdida de registros"};
const temp = value => value == null ? "—" : `${value.toFixed(2)} °C`;
const date = value => value ? new Date(value).toLocaleString() : "Desconocida";
let busy = false;
let current = null;
let offsets = {history:null, events:null};
async function fetchPage(device, basis, type, offset=0, limit=50) {
  const params = new URLSearchParams({device_id:device,time_basis:basis,record_type:type,offset,limit});
  const response = await fetch(`/api/v2/records?${params}`, {cache:"no-store"});
  if (!response.ok) throw new Error(`El servidor respondió HTTP ${response.status}`);
  return response.json();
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
function card(item) {
  const r=item?.record;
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
  $("details").textContent=r ? `Medición: ${date(r.observed_at)} · Recibida: ${date(item.received_at)} · Sensor: ${r.sensor_status} · Alimentación: ${r.power_source}` : "No hay resúmenes para este dispositivo.";
}
async function load(kind=null) {
  if (busy) return;
  const device=$("device").value.trim(), basis=$("basis").value;
  if (!device) {$("notice").textContent="Ingresá el ID del dispositivo.";return;}
  if (kind && (current?.device!==device || current?.basis!==basis)) kind=null;
  busy=true; $("refresh").disabled=true;
  $("notice").className=""; $("notice").textContent="Consultando…";
  try {
    if (kind) {
      const page=await fetchPage(device,basis,kind==="history" ? "temperature_summary" : "event",offsets[kind]);
      rows(kind,page.items,kind,true); offsets[kind]=page.next_offset;
    } else {
      card(null); rows("history",[],"history");rows("events",[],"events");
      offsets={history:null,events:null};
      const [summaries,events,latest]=await Promise.all([
        fetchPage(device,basis,"temperature_summary"),fetchPage(device,basis,"event"),fetchPage(device,"received","temperature_summary",0,1)]);
      rows("history",summaries.items,"history");rows("events",events.items,"events");card(latest.items[0]);
      offsets={history:summaries.next_offset,events:events.next_offset}; current={device,basis};
    }
    $("notice").textContent=`Consulta actualizada: ${new Date().toLocaleTimeString()}. Esto no confirma que el ESP32 esté conectado.`;
  } catch(error) {$("notice").className="error";$("notice").textContent=`No se pudieron actualizar los datos: ${error.message}`;}
  finally {busy=false;$("refresh").disabled=false;for(const key of ["history","events"]) $("more-"+key).hidden=offsets[key]==null;}
}
$("filters").addEventListener("submit",event=>{event.preventDefault();load();});
for(const key of ["history","events"]) $("more-"+key).addEventListener("click",()=>load(key));
setInterval(()=>{if(!document.hidden && document.activeElement!==$("device")) load();},30000);
load();

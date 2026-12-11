'use strict';

let telemetryRaw = {};
let telemetryRows = [];
let telemetryRawSignature = '';
const telemetrySignatures = new Map();
const telemetryDash = '—';
const telemetryValue = (value, suffix='') => value === null || value === undefined || value === '' ? telemetryDash : `${value}${suffix}`;
const telemetryNumber = (value, suffix='', digits=0) => Number.isFinite(value) ? `${Number(value.toFixed(digits))}${suffix}` : telemetryDash;
const telemetryLabel = value => value === true || value === 'enable' ? 'Enabled' : value === false || value === 'disable' ? 'Disabled' : typeof value === 'string' ? value.replaceAll('_',' ').replace(/\b\w/g,c => c.toUpperCase()) : telemetryDash;
const telemetryBool = value => value === true ? 'Present' : value === false ? 'Not detected' : telemetryDash;
const telemetryHex = value => Number.isInteger(value) ? `0x${value.toString(16).toUpperCase().padStart(8,'0')}` : telemetryDash;

function telemetryUpdate(selector, signature, html) {
  const element = $(selector);
  if (!element || telemetrySignatures.get(selector) === signature) return;
  telemetrySignatures.set(selector,signature);
  const opened = new Set([...element.querySelectorAll('details[open][data-slot]')].map(item => item.dataset.slot));
  element.innerHTML = html;
  for (const item of element.querySelectorAll('details[data-slot]')) if (opened.has(item.dataset.slot)) item.open = true;
}
function telemetryList(rows) {
  return `<dl class="data-list">${rows.map(([name,value]) => `<div class="data-row"><dt>${escapeHTML(name)}</dt><dd${value === telemetryDash ? ' class="unavailable"' : ''}>${escapeHTML(value)}</dd></div>`).join('')}</dl>`;
}
function spoolCard(slot, unit) {
  const color = /^#[0-9a-f]{6}$/i.test(slot.color || '') ? slot.color : '#444444';
  const colors = (slot.colors || []).filter(item => /^#[0-9a-f]{6}$/i.test(item));
  const fill = colors.length > 1 ? `linear-gradient(130deg,${colors.join(',')})` : color;
  const amount=window.P1SFilamentRemaining.describe(slot);
  const phase = -(performance.now()/1000 % (slot.motion==='feeding'?15:1.5)).toFixed(3);
  const range = Number.isFinite(slot.nozzle_min_c) && Number.isFinite(slot.nozzle_max_c) ? `${slot.nozzle_min_c}–${slot.nozzle_max_c} °C` : telemetryDash;
  const extra = slot.present ? telemetryList([
    ['Material',telemetryValue(slot.material)],['Brand',telemetryValue(slot.vendor)],['Preset',telemetryValue(slot.preset)],
    ['Color code',telemetryValue(slot.color_code)],['Filament diameter',telemetryNumber(slot.diameter_mm,' mm',2)],
    ['Original net filament mass',telemetryNumber(slot.spool_weight_g,' g')],['Remaining reading',amount.title],['Nozzle range',range],['Bed temperature',telemetryNumber(slot.bed_temp_c,' °C')],
    ['Flow dynamics K',telemetryNumber(slot.k,'',3)],['Flow N',telemetryNumber(slot.n,'',3)],['RFID',slot.rfid ? 'Identified' : 'Not identified'],
    ['Calibration ID',telemetryValue(slot.calibration_id)],['Total length',Number.isFinite(slot.total_length_mm) ? telemetryNumber(slot.total_length_mm/1000,' m',1) : telemetryDash],
    ['Drying profile',Number.isFinite(slot.drying_temp_c) ? `${slot.drying_temp_c} °C${Number.isFinite(slot.drying_time_h)?` · ${slot.drying_time_h} h`:''}` : telemetryDash]
  ]) : '<p class="field-help">No filament reported in this slot.</p>';
  return `<details class="spool-card ${escapeHTML(slot.motion || 'idle')} ${slot.active?'active':''} ${slot.present?'':'empty'}" data-slot="${escapeHTML(unit+'-'+slot.slot)}" style="--filament:${fill};--spool-delay:${phase}s"><summary aria-label="Slot ${escapeHTML(slot.slot)}: ${escapeHTML(slot.name)}${slot.active?', active':''}. View filament details"><div class="spool-top"><span class="spool-id">SLOT ${escapeHTML(slot.slot)}</span>${slot.active?'<span class="spool-active">IN USE</span>':'<span class="micro">+</span>'}</div><div class="spool-visual" aria-hidden="true"><span class="spool-ring"></span></div><strong class="spool-name">${escapeHTML(slot.name)}</strong><div class="spool-subtitle">${escapeHTML(slot.vendor || (slot.present ? slot.material || 'Unidentified' : 'Available'))}</div><div class="spool-remaining"><span>${slot.present?'Remaining':'No spool'}</span><strong><span class="spool-grams" title="${escapeHTML(amount.title)}">${escapeHTML(amount.label)}</span>${slot.present?`<span class="spool-percent">${escapeHTML(amount.detail)}</span>`:''}</strong></div><div class="spool-track ${slot.present&&amount.gauge===null?'is-unverified':''}" title="${escapeHTML(amount.title)}"><span style="width:${amount.gauge===null?0:Math.max(0,Math.min(100,amount.gauge))}%"></span></div></summary><div class="spool-details">${extra}</div></details>`;
}
function amsHTML(ams) {
  const units = ams.units || [];
  let html = units.map(unit => `<section class="ams-unit"><div class="ams-unit-head"><div class="ams-unit-title"><h3>${escapeHTML(unit.name)}</h3><span>${unit.slots.filter(slot=>slot.present).length} / ${unit.slots.length}</span></div><div class="ams-environment"><span title="Relative humidity reported by the AMS"><svg><use href="#i-drop"/></svg><strong>${telemetryNumber(unit.humidity_percent,'%')}</strong> RH<span class="ams-humidity-level">${Number.isFinite(unit.humidity_level)?`Level ${unit.humidity_level}/5`:''}</span></span><span title="Internal AMS temperature"><strong>${telemetryNumber(unit.temperature_c,'°',1)}</strong> C</span></div></div><div class="spool-grid">${unit.slots.map(slot=>spoolCard(slot,unit.id)).join('')}</div><div class="ams-unit-foot"><span>${Number.isFinite(unit.drying_remaining_minutes) && unit.drying_remaining_minutes>0 ? `Drying · ${unit.drying_remaining_minutes} min left${unit.drying_target_c?` · ${unit.drying_target_c} °C`:''}` : (ams.motion==='loading' || ams.motion==='unloading')?`<span class="spool-motion-label">${ams.motion==='loading'?'Loading filament…':'Unloading filament…'}</span>`:escapeHTML(ams.state || 'Connected')}</span><span>Remaining amounts are printer estimates</span></div></section>`).join('');
  const external = ams.external_spool;
  if (external?.present || external?.active) {
    const color = /^#[0-9a-f]{6}$/i.test(external.color || '') ? external.color : '#444444';
    html += `<div class="external-spool"><span class="external-color" style="--filament:${color}"></span><div><strong>External spool · ${escapeHTML(external.name)}</strong><p>${escapeHTML(external.material || 'Material not reported')}${external.diameter_mm ? ` · ${external.diameter_mm} mm` : ''}</p></div><span class="badge ${external.active?'good':''}">${external.active?'IN USE':'CONFIGURED'}</span></div>`;
  }
  return html || '<div class="telemetry-empty">No AMS or filament details reported yet.<br>Connect your printer to see its materials.</div>';
}
function flattenTelemetry(value, prefix='', result=[]) {
  if (value && typeof value === 'object') {
    const entries = Object.entries(value);
    if (!entries.length && prefix) result.push([prefix,Array.isArray(value)?'[]':'{}']);
    for (const [key,item] of entries) flattenTelemetry(item,Array.isArray(value)?`${prefix}[${key}]`:prefix?`${prefix}.${key}`:key,result);
  } else result.push([prefix,value === null ? 'null' : String(value)]);
  return result;
}
function renderTelemetryFields() {
  if (!$('#reported-details').open) return;
  const query = $('#telemetry-search').value.toLowerCase().trim();
  const rows = query ? telemetryRows.filter(([key,value]) => `${key} ${value}`.toLowerCase().includes(query)) : telemetryRows;
  $('#telemetry-fields').innerHTML = rows.length ? rows.map(([key,value]) => `<tr><td>${escapeHTML(key)}</td><td>${escapeHTML(value)}</td></tr>`).join('') : '<tr><td colspan="2">No matching fields.</td></tr>';
  $('#telemetry-match-count').textContent = `${rows.length} of ${telemetryRows.length} reported values`;
}
function renderTelemetry(state) {
  const printer = state.printer, data = printer.telemetry || {}, hardware = data.hardware || {}, ams = data.ams || {}, stage = data.stage || {}, speed = data.speed || {}, health = data.health || {};
  const signature = JSON.stringify(ams);
  for (const mount of $$('[data-ams-view]')) {
    telemetryUpdate(`[data-ams-view="${mount.dataset.amsView}"]`,signature,amsHTML(ams));
    mount.classList.toggle('stale',!printer.fresh);
  }
  const units = ams.units || [];
  const slotCount = units.reduce((sum,unit) => sum+unit.slots.length,0);
  $('#ams-count').textContent = units.length ? `${units.length} UNIT${units.length===1?'':'S'} · ${slotCount} SLOTS` : 'WAITING FOR AMS';
  $('#nav-ams-count').textContent = slotCount ? `${slotCount} SLOTS` : 'DETAILS';
  setBadge('#printer-page-connection',printer.fresh ? printer.state : printer.connected ? 'STALE' : 'OFFLINE',printer.fresh ? 'good' : printer.connected ? 'warning' : '');
  $('#printer-page-identity').textContent = state.settings.printer.serial ? `SN ${state.settings.printer.serial}` : 'Waiting for your saved printer';
  $('#telemetry-live-dot').classList.toggle('good',printer.fresh);
  $('#telemetry-freshness').textContent = printer.fresh ? `Live · ${printer.status_age_seconds ?? 0}s ago` : printer.connected ? `Last known status · ${printer.status_age_seconds ?? '—'}s ago` : 'Printer disconnected';
  $('#printer-transport').textContent = `${(printer.connection_mode || 'lan').toUpperCase()} MQTT`;
  const active = ams.active_filament;
  const glance = [
    ['Nozzle',telemetryNumber(printer.nozzle_temp), '°C',`Target ${telemetryNumber(printer.nozzle_target,'°')}`],
    ['Print bed',telemetryNumber(printer.bed_temp), '°C',`Target ${telemetryNumber(printer.bed_target,'°')}`],
    ['Print progress',telemetryNumber(printer.progress), '%',Number.isFinite(printer.layer)?`Layer ${printer.layer} / ${printer.total_layers ?? '—'}`:'Layer not reported'],
    ['Active material',active?.material || telemetryDash,'',active ? `${active.unit_name}${active.slot==='External'?'':` · Slot ${active.slot}`}` : 'No active spool reported']
  ];
  telemetryUpdate('#printer-at-glance',JSON.stringify(glance),glance.map(([label,value,unit,note]) => `<div class="device-stat"><span>${escapeHTML(label)}</span><strong>${escapeHTML(value)}<small>${value===telemetryDash?'':escapeHTML(unit)}</small></strong><p>${escapeHTML(note)}</p></div>`).join(''));
  const fans = data.fans || {};
  telemetryUpdate('#printer-fans',JSON.stringify([fans,printer.fresh]),[['part','Part cooling'],['auxiliary','Auxiliary cooling'],['chamber','Chamber exhaust'],['heatbreak','Heatbreak']].map(([key,name]) => `<div class="fan-row ${fans[key]>0 && printer.fresh?'spinning':''}"><svg><use href="#i-fan"/></svg><div><div class="fan-name">${name}</div><div class="fan-meter"><span style="width:${Number.isFinite(fans[key])?fans[key]:0}%"></span></div></div><strong>${telemetryNumber(fans[key])}<small>${Number.isFinite(fans[key])?'%':''}</small></strong></div>`).join(''));
  const hardwareRows = [['Nozzle',`${telemetryNumber(hardware.nozzle_diameter_mm,' mm',2)} · ${telemetryLabel(hardware.nozzle_type)}`],['Print speed',speed.profile ? `${speed.profile}${Number.isFinite(speed.percent)?` · ${speed.percent}%`:''}` : telemetryDash],['Extruder filament',Number.isInteger(data.reported?.hw_switch_state) ? (data.reported.hw_switch_state & 1 ? 'Detected' : 'Not detected') : telemetryDash],['Printer IP',telemetryValue(state.settings.printer.host)],['Wi-Fi signal',telemetryValue(hardware.wifi_signal)],['SD card',telemetryBool(hardware.sd_card_present)],['Chamber light',telemetryLabel(hardware.chamber_light)],['Connection',`${printer.connection_mode === 'cloud'?'Bambu Cloud':'Local LAN'} · ${printer.connected?'Connected':'Disconnected'}`],['Control access',printer.control?.blocked ? 'Signed commands required' : printer.control?.state === 'compatible' ? 'Direct MQTT permitted' : printer.fresh && printer.control?.manual_allowed ? 'Manual controls available' : 'Unverified']];
  telemetryUpdate('#printer-hardware',JSON.stringify(hardwareRows),telemetryList(hardwareRows));
  const mins = printer.remaining_minutes;
  const jobRows = [['File',printer.filename || telemetryDash],['State',telemetryLabel(printer.state)],['Stage',telemetryValue(stage.name)],['Layers',Number.isFinite(printer.layer)?`${printer.layer} / ${printer.total_layers ?? '—'}`:telemetryDash],['Remaining time',Number.isFinite(mins)?`${Math.floor(mins/60)}h ${mins%60}m`:telemetryDash],['Print source',telemetryLabel(stage.print_type)],['Reported G-code line',Number.isFinite(stage.gcode_line)?stage.gcode_line.toLocaleString():telemetryDash],['Speed profile',speed.profile || telemetryDash],['File preparation',telemetryNumber(stage.file_preparation_percent,'%')]];
  telemetryUpdate('#printer-job-details',JSON.stringify(jobRows),telemetryList(jobRows));
  const modules = hardware.modules || [];
  $('#printer-firmware-count').textContent = `${modules.length} MODULE${modules.length===1?'':'S'}`;
  telemetryUpdate('#printer-firmware',JSON.stringify(modules),modules.length ? `<div class="module-list">${modules.map(module => `<div class="module-item"><div><strong>${escapeHTML(module.name === 'ota' ? 'Printer firmware' : telemetryLabel(module.name))}</strong><small>${escapeHTML([module.project,module.hardware && `HW ${module.hardware}`].filter(Boolean).join(' · ') || 'Firmware module')}</small></div><span>${escapeHTML(module.firmware || telemetryDash)}</span></div>`).join('')}</div>` : '<div class="telemetry-empty">Waiting for firmware information.</div>');
  const issues = health.issue_count || 0;
  const healthReported = health.reported;
  setBadge('#printer-health-badge',issues ? `${issues} ISSUE${issues===1?'':'S'}` : healthReported ? 'CLEAR' : 'WAITING',issues ? 'warning' : healthReported ? 'good' : '');
  const diagnostics = `${healthReported && !issues ? '<div class="diagnostic-good"><svg><use href="#i-shield"/></svg>No active errors reported</div>' : ''}${issues ? `<div class="diagnostic-warning">${health.print_error?`Print error ${telemetryHex(health.print_error)}`:'Printer reported HMS diagnostics'}</div>` : ''}${telemetryList([['Print error',health.print_error === 0 ? 'None' : telemetryHex(health.print_error)],['HMS entries',healthReported?String((health.hms || []).length):telemetryDash],['Chamber temperature','Not measured by P1S'],['Command authorization',printer.control?.blocked?'Monitoring only':printer.control?.state === 'compatible'?'Direct MQTT permitted':printer.fresh && printer.control?.manual_allowed?'Manual controls available':'Unverified']])}${(health.issues || []).map(item => `<div class="error-card ${escapeHTML(item.severity)}"><code class="error-code">${escapeHTML(item.code)}</code><p class="error-message">${escapeHTML(item.message)}</p><a class="text-link" href="${escapeHTML(item.guide_url)}" target="_blank" rel="noreferrer">Open Bambu guide ↗</a></div>`).join('')}<p><a href="#errors" class="text-link">All errors &amp; history ↗</a></p>`;
  telemetryUpdate('#printer-diagnostics',JSON.stringify([health,printer.control]),diagnostics);
  const camera = data.camera || {}, upgrade = data.upgrade || {};
  const cameraRows = [['Selected camera',sourceNames[state.settings.camera.kind]],['Monitor',state.monitor.running?'Running':'Stopped'],['Camera frames',state.camera.fresh?'Live':'Waiting / stopped'],['Recording',telemetryLabel(camera.ipcam_record)],['Timelapse',telemetryLabel(camera.timelapse)],['Resolution',state.camera.resolution ? state.camera.resolution.join(' × ') : telemetryValue(camera.resolution)],['Firmware update',telemetryValue(upgrade.status || (upgrade.new_version_state === 0 ? 'No update reported' : upgrade.new_version_state))],['SD card',telemetryBool(hardware.sd_card_present)]];
  telemetryUpdate('#printer-camera-details',JSON.stringify(cameraRows),telemetryList(cameraRows));
  telemetryRaw = {print:data.reported || {},info:data.reported_info || {}};
  const rawSignature = JSON.stringify(telemetryRaw);
  if (rawSignature !== telemetryRawSignature) {
    telemetryRawSignature = rawSignature;
    telemetryRows = flattenTelemetry(telemetryRaw);
    $('#reported-field-count').textContent = `${telemetryRows.length} values · search and export the full status`;
    renderTelemetryFields();
  }
}
$('#telemetry-search').addEventListener('input',renderTelemetryFields);
$('#reported-details').addEventListener('toggle',renderTelemetryFields);
$('#telemetry-export').addEventListener('click',() => {
  if (!currentState?.printer.telemetry) {toast('Connect your printer to export its status.',true);return;}
  const blob = new Blob([JSON.stringify({captured_at:new Date().toISOString(),connection_mode:currentState.printer.connection_mode,status_fresh:currentState.printer.fresh,...telemetryRaw},null,2)],{type:'application/json'});
  const url = URL.createObjectURL(blob), link = document.createElement('a');
  link.href=url;link.download='printwatch-printer-status.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
});
if (currentState) renderTelemetry(currentState);

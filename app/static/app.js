'use strict';

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];
const escapeHTML = (value) => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const sourceNames = {bambu:'P1S built-in camera',usb:'External USB camera',browser:'Browser webcam',snapshot:'External snapshot camera',stream:'External MJPEG / RTSP camera'};
let currentState = null;
let stateVersion = 0;
let settingsLoaded = false;
let activeView = 'monitor';
let eventsCache = [];
let eventFilter = 'all';
let observedEvents = null;
let selectedFile = null;
let originalURL = null;
let testResult = null;
let currentImageMode = 'annotated';
let webcamStream = null;
let webcamTimer = null;
let webcamBusy = false;
let webcamOpening = null;
let monitorStarting = false;
let settingsDirty = false;
let settingsRevision = 0;
let settingsSave = null;
let settingsSaveTimer;
let pollBusy = false;
let lastFrameCount = -1;
let toastTimer;

async function api(path, {method='GET', body, form} = {}) {
  const headers = {'X-Printwatch-Request':'1'};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const response = await fetch(path, {method, headers, body:form || (body === undefined ? undefined : JSON.stringify(body)), cache:'no-store'});
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const message = typeof data.detail === 'string' ? data.detail : Array.isArray(data.detail) ? data.detail.map(item => item.msg).join('; ') : `Request failed (${response.status}).`;
    throw new Error(message);
  }
  if (method !== 'GET') stateVersion++;
  return data;
}

function toast(message, error=false) {
  clearTimeout(toastTimer);
  $('#toast').textContent = message;
  $('#toast').classList.toggle('error',error);
  $('#toast').hidden = false;
  toastTimer = setTimeout(() => $('#toast').hidden = true, error ? 11000 : 5000);
}

async function withBusy(button, action) {
  if (button.classList.contains('busy')) return;
  button.disabled = true;
  button.classList.add('busy');
  try { await action(); }
  catch (error) { toast(error.message, true); }
  finally { button.classList.remove('busy'); button.disabled = false; await refresh(); }
}

function showView() {
  const next = location.hash.slice(1).split('?')[0] || 'monitor';
  activeView = ['monitor','printer','files','print-history','cancel-recovery','images','videos','learning','events','settings','controls','ams','developer','network','queue','chat','errors'].includes(next) ? next : 'monitor';
  $$('.view').forEach(view => view.hidden = view.id !== `view-${activeView}`);
  $$('.nav-link').forEach(link => { const selected=link.dataset.view===activeView; link.classList.toggle('active',selected); if(selected)link.setAttribute('aria-current','page');else link.removeAttribute('aria-current'); });
  $('#breadcrumb').textContent = {errors:'Errors & diagnostics',chat:'Gemini chat',monitor:'Dashboard',printer:'Device & Calibration',files:'Files & Storage','print-history':'Print History','cancel-recovery':'Recover Print',images:'Image lab',videos:'Video lab',learning:'Learning',events:'Logs',settings:'Settings',controls:'Controls',ams:'AMS / Filament',developer:'Developer Tools',network:'Network',queue:'Print Queue'}[activeView];
  if (activeView === 'events') refreshEvents();
}
window.addEventListener('hashchange', showView);

function setHealth(selector, message, kind='') {
  const el = $(selector);
  el.className = `health ${kind}`;
  el.replaceChildren(Object.assign(document.createElement('i'), {}), document.createTextNode(message));
}
function setBadge(selector, text, kind='') {
  const el = $(selector); el.textContent = text; el.className = `badge ${kind}`;
}
function metric(selector, value, unit) {
  $(selector).innerHTML = `${value == null ? '—' : escapeHTML(Math.round(value))}<small> ${unit}</small>`;
}
function disableUnlessBusy(selector, disabled) { $(selector).disabled = disabled || $(selector).classList.contains('busy'); }

function renderState(state) {
  $('#open-skip-objects').hidden = !state.features?.skip_objects || state.printer.connection_mode !== 'lan'
    || !['RUNNING', 'PAUSE'].includes(state.printer.state);
  $('#open-skip-objects').disabled = !state.printer.fresh || state.printer.control?.blocked;
  const monitorWasRunning = currentState?.monitor.running;
  currentState = state;
  if (typeof renderTelemetry === 'function') renderTelemetry(state);
  if (typeof renderStudio === 'function') renderStudio(state);
  if (typeof renderCloud === 'function') renderCloud(state.cloud, state.monitor);
  if (!settingsLoaded) { populateSettings(state.settings); settingsLoaded = true; }
  const {model, monitor, printer, camera, settings, result} = state;
  const controls = printer.control || {};
  const controlBlocked = !!controls.blocked;
  const compatibility = controls.firmware ? `Firmware ${controls.firmware} · ` : '';
  $('#control-compatibility').textContent = compatibility + (controlBlocked ? controls.reason : controls.state === 'compatible' ? 'Printer reports unsigned MQTT control is permitted. Confirm a manual pause during a supervised test before relying on auto-pause.' : printer.connection_mode==='lan' ? 'Manual LAN controls are available with fresh status. This firmware does not report its authorization field; requested actions are checked against printer status.' : 'Control compatibility is not yet verified.');
  $('#control-compatibility').classList.toggle('warning',controlBlocked);
  $('#printer-control-note').hidden = !controlBlocked && !controls.last_error;
  $('#printer-control-note').textContent = controlBlocked ? 'Monitoring only. This printer requires signed commands for pause, resume and cancel. See Settings for control compatibility.' : controls.last_error || '';
  setBadge('#control-badge',controlBlocked ? 'MONITORING ONLY' : controls.state === 'compatible' ? 'MQTT COMPATIBLE' : printer.fresh && controls.manual_allowed ? 'MANUAL CONTROLS AVAILABLE' : 'CONTROL UNVERIFIED',controlBlocked ? 'warning' : '');
  setHealth('#model-health', model.status === 'ready' ? (settings.detection.engine === 'ensemble' ? 'Ensemble ready' : 'YOLO ready') : model.status === 'loading' || model.status === 'not_loaded' ? 'Model loading' : 'Model unavailable', model.status === 'ready' ? 'good' : model.error ? 'bad' : 'warn');
  setHealth('#camera-health', camera.fresh && monitor.running ? 'Camera live' : monitor.running ? 'Camera waiting' : 'Camera standby', camera.fresh && monitor.running ? 'good' : '');
  setHealth('#printer-health', printer.fresh ? `Printer connected · ${printer.connection_mode === 'cloud' ? 'Cloud' : 'LAN'}` : printer.connected ? 'Printer status stale' : 'Printer offline', printer.fresh ? 'good' : printer.connected ? 'warn' : '');
  $('#sidebar-printer').textContent = printer.fresh ? printer.state.toLowerCase().replace('_',' ') : printer.connected ? 'Waiting for status' : 'Not connected';
  $('#printer-dot').classList.toggle('good', printer.fresh);
  $('#nav-live-dot').classList.toggle('on', monitor.running);
  $('#device-label').textContent = settings.detection.device.toUpperCase();
  $('#source-label').textContent = sourceNames[settings.camera.kind];
  const button = $('#monitor-toggle');
  if (!button.classList.contains('busy')) {
    button.innerHTML = `<svg><use href="#${monitor.running ? 'i-pause':'i-play'}"/></svg><span>${monitor.running ? 'Stop monitoring':'Start monitoring'}</span>`;
    button.disabled = !monitor.running && model.status !== 'ready';
  }
  $('#settings-running').hidden = !monitor.running;
  disableUnlessBusy('#save-settings', monitor.running);
  disableUnlessBusy('#discover-printer', monitor.running);
  const resultFresh = monitor.running && camera.fresh && camera.connection_state!=='reconnecting' && monitor.result_age_seconds != null && monitor.result_age_seconds < 10;
  const showFrame = result && monitor.frame_count > 0;
  $('#live-image').hidden = !showFrame;
  $('#feed-empty').hidden = !!showFrame;
  $('#feed-overlay').hidden = !showFrame;
  if (showFrame && lastFrameCount !== monitor.frame_count) {
    $('#live-image').src = `/api/frame.jpg?v=${Date.now()}`;
    lastFrameCount = monitor.frame_count;
  }
  if (!showFrame) { lastFrameCount = -1; }
  $('#frame-age').textContent = monitor.running ? `${monitor.result_age_seconds ?? '—'}s since analysis` : 'Monitoring stopped';
  $('.live-indicator').textContent = resultFresh ? '● LIVE' : '● LAST FRAME';
  const cameraStateLabel=camera.connection_state==='waiting'?'WAITING FOR FRAME':camera.connection_state==='reconnecting'?'RECONNECTING':camera.connection_state==='live'?'ANALYZING':'CONNECTING';
  setBadge('#feed-badge', resultFresh ? 'MONITORING' : monitor.running ? cameraStateLabel : 'STANDBY', resultFresh ? 'good' : monitor.running ? 'warning' : '');
  $('#feed-dot').classList.toggle('good', resultFresh);
  $('#browser-reconnect').hidden = !(monitor.running && settings.camera.kind === 'browser' && !webcamStream);
  metric('#metric-inference', result?.inference_ms, 'ms');
  $('#metric-frames').textContent = monitor.frame_count.toLocaleString();
  metric('#metric-nozzle', printer.nozzle_temp, '°C'); metric('#metric-bed', printer.bed_temp, '°C');
  $('#nozzle-target').textContent = printer.nozzle_target == null ? 'Waiting for printer' : `Target ${printer.nozzle_target}°C`;
  $('#bed-target').textContent = printer.bed_target == null ? 'Waiting for printer' : `Target ${printer.bed_target}°C`;
  const hasJob = printer.connected && printer.state !== 'UNKNOWN';
  setBadge('#job-state', printer.fresh ? printer.state : printer.connected ? 'REFRESHING' : settings.printer.auto_connect && settings.printer.serial ? 'RECONNECTING' : 'OFFLINE', printer.fresh && printer.state === 'RUNNING' ? 'good' : printer.state === 'PAUSE' ? 'warning' : '');
  $('#job-filename').textContent = hasJob ? printer.filename : settings.printer.auto_connect && settings.printer.serial ? 'Connecting saved printer…' : 'Ready when you are';
  $('#job-filename').title = printer.filename;
  $('#job-subtitle').textContent = printer.fresh ? printer.layer != null ? `Layer ${printer.layer} of ${printer.total_layers ?? '—'}` : 'Live printer status' : printer.error || (printer.connected ? 'Waiting for fresh status · refreshing automatically' : settings.printer.connection_mode === 'cloud' && !state.cloud?.authenticated ? 'Sign in once in Settings · connection then restores automatically' : 'Reconnecting with your saved settings');
  const percentage = printer.fresh && printer.progress != null ? Math.max(0,Math.min(100,printer.progress)) : null;
  $('#job-percent').textContent = percentage == null ? '—' : `${percentage}%`;
  $('#job-progress').style.width = `${percentage || 0}%`;
  const remaining = printer.remaining_minutes;
  $('#job-remaining').textContent = !printer.fresh || remaining == null ? 'No active job' : remaining >= 60 ? `${Math.floor(remaining/60)}h ${remaining%60}m left` : `${remaining}m left`;
  disableUnlessBusy('#pause-button', controlBlocked || !printer.fresh || printer.state !== 'RUNNING' || monitor.action_in_progress);
  disableUnlessBusy('#resume-button', controlBlocked || !printer.fresh || printer.state !== 'PAUSE' || monitor.action_in_progress);
  disableUnlessBusy('#cancel-button', controlBlocked || !printer.fresh || !['RUNNING','PAUSE','PREPARE','SLICING'].includes(printer.state) || monitor.action_in_progress);
  ['#pause-button','#resume-button','#cancel-button'].forEach(selector => $(selector).title = controlBlocked ? 'Printer requires signed commands. Use Bambu Handy/Studio, or configure LAN Only + Developer Mode.' : '');
  ['#light-on','#light-off'].forEach(s => disableUnlessBusy(s,!printer.fresh));
  for (const name of ['spaghetti','stringing','zits']) {
    const value = result?.scores?.[name];
    $(`#score-${name}`).textContent = value == null ? '—' : value > 0 ? `${Math.round(value*100)}%` : 'None detected';
    $(`#bar-${name}`).style.width = `${(value || 0)*100}%`;
  }
  $('#signal-note').textContent = result?.review ? `${result.review.message}${result.stage === 'first_layer' ? ' Early-layer guard active.' : ''}` : !result ? 'Waiting for the first analyzed frame.' : result.count ? `${result.count} possible defect${result.count===1?'':'s'} in the latest frame. Scores describe model confidence.` : 'No target defects detected at this threshold. Continue inspecting your print.';
  setBadge('#arm-badge', monitor.action_in_progress ? 'PAUSING' : monitor.armed ? 'ARMED' : 'DISARMED', monitor.armed ? 'good' : monitor.action_in_progress ? 'warning' : '');
  const rules = settings.detection;
  if (!$('#auto-arm-always').disabled) $('#auto-arm-always').checked = rules.auto_arm ?? true;
  $('#rule-summary').innerHTML = `${escapeHTML(rules.pause_classes.join(', ') || 'No pause classes')} · ≥${Math.round(rules.pause_confidence*100)}%<br>${rules.consecutive_frames} frames over at least ${rules.minimum_seconds} seconds`;
  const policy = monitor.policy;
  $('#guard-description').textContent = monitor.armed ? 'Watching for sustained, corroborated evidence.' : rules.auto_arm ? 'Always auto-arm is on. Waiting for readiness.' : 'Watch first. Arm when you’re ready.';
  $('#guard-status').textContent = monitor.action_in_progress ? 'Pause requested. Waiting for printer confirmation…' : policy.latched ? 'Alert latched. Inspect the print and acknowledge before continuing.' : policy.warming_up ? `Warming up · ${Math.ceil(policy.warmup_remaining)} seconds remaining` : policy.streak ? `Checking ${policy.class}: ${policy.streak}/${policy.required} frames · ${policy.duration_seconds}/${policy.minimum_seconds}s` : monitor.armed ? 'Armed. Only a RUNNING print can be paused.' : 'Monitoring only. Automatic printer commands are off.';
  if (policy.guard_note) $('#guard-status').textContent += ` ${policy.guard_note}`;
  const earlyBlocked = rules.first_layer_guard && !(printer.fresh && printer.layer_fresh && Number.isFinite(printer.layer) && printer.layer > 3 && printer.state === 'RUNNING');
  if (earlyBlocked && !policy.guard_note) $('#guard-status').textContent += ' Early/unknown layers: alerts only; automatic pause is blocked.';
  const armButton = $('#arm-button');
  armButton.innerHTML = monitor.armed ? 'Disarm auto-pause' : 'Arm auto-pause <svg><use href="#i-arrow"/></svg>';
  armButton.classList.toggle('armed',monitor.armed);
  disableUnlessBusy('#arm-button', !monitor.armed && (controlBlocked || !resultFresh || !printer.fresh || printer.state !== 'RUNNING' || monitor.action_in_progress || earlyBlocked));
  armButton.title = controlBlocked ? controls.reason : earlyBlocked ? 'Wait for a fresh printer layer above 3. Early layers are alerts only.' : printer.state !== 'RUNNING' ? 'Start a supervised print before arming auto-pause.' : '';
  if (controlBlocked) $('#guard-status').textContent = 'Alerts only · the printer requires signed commands, so this app cannot automatically pause it in the current mode.';
  $('#reset-alert').hidden = !policy.latched;
  const errors = [model.error,monitor.error,monitor.running ? camera.error : null].filter(Boolean);
  $('#monitor-error').hidden = !errors.length;
  $('#monitor-error').textContent = errors.join(' ');
  $('#connect-status').textContent = printer.fresh ? `Connected · ${printer.state}` : printer.connected ? 'Connected · refreshing status automatically' : printer.error || (settings.printer.serial && settings.printer.auto_connect ? 'Saved printer reconnects automatically' : '');
  disableUnlessBusy('#analyze-button', !selectedFile || model.status !== 'ready');
  if (monitorWasRunning && !monitor.running && !monitorStarting && webcamStream) stopWebcam();
  if (typeof renderController === 'function') renderController(state);
  if (typeof renderDeveloper === 'function') renderDeveloper(state);
  if (typeof renderArmingExplanation === 'function') renderArmingExplanation(state);
  window.P1SPreview?.render(state);
  window.P1SGemini?.render(state);
  window.P1SErrors?.render(state);
  window.P1SBedGuard?.render(state);
  window.P1SPowerRecovery?.render(state);
  window.P1SDashboard?.render(state);
  window.P1SLighting?.render(state);
  window.P1SConsole?.render(state);
}

async function refresh() {
  if (pollBusy) return;
  pollBusy = true;
  const version = stateVersion;
  try { const state = await api('/api/state'); if (version === stateVersion) renderState(state); $('#server-error').hidden = true; }
  catch (error) { console.error('Dashboard refresh failed:',error); $('#server-error').hidden = false; if(typeof renderControllerOffline==='function')renderControllerOffline(); }
  finally { pollBusy = false; }
}

function iconForEvent(kind) { return {test:'i-image',video:'i-video',detection:'i-watch',action:'i-pause',error:'i-watch',warning:'i-shield',system:'i-history'}[kind] || 'i-history'; }
function eventTime(at) { return new Date(at*1000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'}); }
function eventDate(at) { return new Date(at*1000).toLocaleDateString([], {month:'short',day:'numeric'}); }
function renderEvents() {
  $('#recent-events').innerHTML = eventsCache.slice(0,4).map(event => `<div class="recent-row"><span class="recent-icon"><svg><use href="#${iconForEvent(event.kind)}"/></svg></span><strong>${escapeHTML(event.title)}</strong><time>${eventDate(event.at)} · ${eventTime(event.at)}</time></div>`).join('') || '<div class="empty-small">Your monitoring sessions and detections will appear here.</div>';
  if(window.P1SHistory){window.P1SHistory.refresh();return;}
  const events = eventFilter === 'all' ? eventsCache : eventsCache.filter(e => e.kind === eventFilter || (eventFilter==='action' && e.kind==='error'));
  $('#events-list').innerHTML = events.length ? events.map(event => `<article class="event-card">${event.image_url ? `<button class="icon-button snapshot-open" data-id="${event.id}" aria-label="Open snapshot for ${escapeHTML(event.title)}"><img class="event-thumb" src="${event.image_url}" alt="Event snapshot" loading="lazy"></button>` : `<span class="recent-icon"><svg><use href="#${iconForEvent(event.kind)}"/></svg></span>`}<div class="event-content"><div class="event-meta"><span class="badge ${['error','warning'].includes(event.kind)?'warning':''}">${escapeHTML(event.kind.toUpperCase())}</span><span>${eventDate(event.at)}</span></div><h3>${escapeHTML(event.title)}</h3><p>${escapeHTML(event.detail)}</p></div><time>${eventTime(event.at)}</time></article>`).join('') : '<div class="event-empty"><svg><use href="#i-history"/></svg><h3>A fresh start.</h3><p>Image tests, detections, and printer actions will be saved here.</p></div>';
  $$('.snapshot-open').forEach(button => button.addEventListener('click', () => {
    const event = eventsCache.find(item => item.id === button.dataset.id);
    $('#snapshot-title').textContent = event.title;
    $('#snapshot-image').src = event.image_url;
    $('#snapshot-detail').textContent = event.detail;
    $('#snapshot-dialog').showModal();
  }));
}
async function refreshEvents() {
  try {
    const events = await api('/api/events');
    if (observedEvents && !window.P1SErrors) {
      for (const event of events.filter(e => !observedEvents.has(e.id) && ['detection','error'].includes(e.kind))) {
        if ($('#sound-enabled').checked) beep();
        if ('Notification' in window && Notification.permission === 'granted' && localStorage.getItem('printwatch-notifications') === 'true') new Notification(event.title, {body:event.detail,tag:event.id});
      }
    }
    observedEvents = new Set(events.map(e => e.id));
    eventsCache = events; renderEvents();
  } catch { /* The connection banner is handled by refresh(). */ }
}

function confirmation(title, description, label, alternative=null) {
  const dialog = $('#confirm-dialog');
  if (dialog.open) return Promise.resolve(false);
  return new Promise(resolve => {
    const confirm = $('#dialog-confirm');
    const secondary = $('#dialog-alternative');
    $('#dialog-title').textContent = title;
    $('#dialog-description').textContent = description;
    confirm.textContent = label;
    confirm.classList.toggle('primary', !alternative);
    confirm.classList.toggle('danger-subtle', !!alternative);
    secondary.hidden = !alternative;
    secondary.textContent = alternative || '';
    dialog.returnValue = '';
    confirm.onclick = () => dialog.close('confirm');
    secondary.onclick = () => dialog.close('alternative');
    $('#dialog-back').onclick = () => dialog.close();
    $('#dialog-close').onclick = () => dialog.close();
    dialog.onclose = () => {
      const choice = dialog.returnValue;
      resolve(choice === 'alternative' ? 'alternative' : choice === 'confirm');
    };
    dialog.showModal();
    if (alternative) secondary.focus();
  });
}

$('#monitor-toggle').addEventListener('click', () => withBusy($('#monitor-toggle'), async () => {
  if (currentState.monitor.running) { await api('/api/monitor/stop',{method:'POST'}); stopWebcam(); toast('Monitoring stopped. Auto-pause disarmed.'); }
  else {
    monitorStarting = true;
    try {
      await saveSettings();
      if (currentState.settings.camera.kind === 'browser') await openWebcam();
      const state = await api('/api/monitor/start',{method:'POST'});
      renderState(state);
      if (webcamStream) startWebcamFrames();
      toast('Monitoring started. Auto-pause is disarmed.');
    }
    catch (error) { stopWebcam(); throw error; }
    finally { monitorStarting = false; }
  }
  await refreshEvents();
}));
$('#arm-button').addEventListener('click', () => withBusy($('#arm-button'), async () => {
  const armed = currentState.monitor.armed;
  if (!armed && !await confirmation('Arm auto-pause?', 'A sustained detection can send a pause command to your connected P1S while it is printing. Auto-pause disarms after one attempt.\n\nUse a supervised print to verify your camera, thresholds, and manual pause control first.', 'Arm auto-pause')) return;
  if (armed && currentState.settings.detection.auto_arm) await api('/api/auto-arm',{method:'PUT',body:{enabled:false}});
  else await api(`/api/monitor/${armed?'disarm':'arm'}`,{method:'POST'});
  toast(armed ? 'Auto-pause disarmed.' : 'Auto-pause armed. Warm-up started.'); await refreshEvents();
}));
$('#auto-arm-always').addEventListener('change', async event => {
  const input=event.target, enabled=input.checked;
  input.disabled=true;
  try {
    await api('/api/auto-arm',{method:'PUT',body:{enabled}});
    if(currentState)currentState.settings.detection.auto_arm=enabled;
    $('#auto-arm-save-status').textContent=enabled?'Saved · automatically arms when monitoring and the print are ready.':'Saved · automatic arming is off. You can arm manually.';
    toast(enabled?'Always auto-arm enabled.':'Always auto-arm disabled.');
  } catch(error) {input.checked=!enabled;toast(error.message,true);}
  finally {input.disabled=false;await refresh();}
});
$('#reset-alert').addEventListener('click', () => withBusy($('#reset-alert'), async () => { await api('/api/monitor/reset',{method:'POST'}); toast(currentState.settings.detection.auto_arm ? 'Alert acknowledged. Automatic arming resumes when ready.' : 'Alert acknowledged. Auto-pause remains disarmed.'); }));
async function printerAction(action, button) {
  await withBusy(button, async () => {
    if (action === 'stop') {
      const before = currentState.printer;
      const pause = before.state === 'RUNNING' && before.fresh && !before.control?.blocked;
      const choice = await confirmation('Cancel the current print?',
        pause ? 'Pause keeps this job available for Resume. Cancelling ends it.' : 'Cancelling ends the current job.',
        'Cancel print', pause ? 'Pause instead' : null);
      if (!choice) return;
      const now = currentState.printer;
      const priorReport = before.telemetry?.reported || {};
      const report = now.telemetry?.reported || {};
      const identityChanged = ['job_id','task_id','subtask_id','gcode_file'].some(key => priorReport[key] && report[key] && priorReport[key] !== report[key]);
      if (!now.fresh || now.report_meta?.session !== before.report_meta?.session || now.filename !== before.filename || identityChanged ||
          (Number.isFinite(now.layer) && Number.isFinite(before.layer) && now.layer < before.layer)) {
        throw new Error('The current print changed. Open its controls again.');
      }
      if (choice === 'alternative') {
        if (now.state === 'PAUSE') {toast('This print is already paused.');return;}
        action = 'pause';
      }
    }
    const bedHeld = action === 'resume' && currentState.bed_guard?.holding;
    if (action === 'resume' && !await confirmation('Resume this print?', bedHeld ? 'Remove the previous print and inspect the full bed. Clicking Resume confirms that the bed is empty and resumes this job.' : 'Inspect the print and clear any obstruction before resuming.','Resume print')) return;
    toast('Sending command. Waiting for printer confirmation…');
    const result = await api('/api/printer/command',{method:'POST',body:{action, confirm:action==='stop'?'CANCEL PRINT':bedHeld?'BED IS EMPTY':''}});
    if (result.cancel_recovery_id) {
      toast(result.message + ' Recovery details saved under Recover Print.');
      window.P1SCancelRecovery?.refresh?.();
    } else toast(result.message);
    await refreshEvents();
  });
}
[['pause-button','pause'],['resume-button','resume'],['cancel-button','stop'],['light-on','light_on'],['light-off','light_off']].forEach(([id,action]) => $(`#${id}`).addEventListener('click', () => printerAction(action,$(`#${id}`))));

function chooseImage(file) {
  if (!file) return;
  if (file.size > 12*1024*1024) { toast('Choose an image smaller than 12 MB.',true); return; }
  if (!['image/jpeg','image/png','image/webp'].includes(file.type)) { toast('Choose a JPEG, PNG, or WebP photo.',true); return; }
  selectedFile = file; testResult = null;
  if (originalURL) URL.revokeObjectURL(originalURL);
  originalURL = URL.createObjectURL(file);
  $('#test-preview').src = originalURL; $('#test-preview').hidden = false; $('#test-empty').hidden = true;
  $('#test-result').hidden = true; $('#image-tabs').hidden = true; $('#test-error').hidden = true;
  $('#selected-file').hidden = false; $('#selected-file').textContent = `${file.name} · ${(file.size/1024/1024).toFixed(2)} MB`;
  $('#analyze-button').disabled = currentState?.model.status !== 'ready';
}
$('#image-file').addEventListener('change', event => chooseImage(event.target.files[0]));
['dragenter','dragover'].forEach(name => $('#drop-zone').addEventListener(name,event => { event.preventDefault(); $('#drop-zone').classList.add('dragover'); }));
['dragleave','drop'].forEach(name => $('#drop-zone').addEventListener(name,event => { event.preventDefault(); $('#drop-zone').classList.remove('dragover'); }));
$('#drop-zone').addEventListener('drop',event => chooseImage(event.dataTransfer.files[0]));
$('#test-confidence').addEventListener('input',event => $('#test-confidence-value').textContent = `${event.target.value}%`);
$('#analyze-button').addEventListener('click', () => withBusy($('#analyze-button'), async () => {
  if (!selectedFile) return;
  $('#test-error').hidden = true; $('#analyze-button').textContent = 'Inspecting image…';
  const form = new FormData(); form.append('file',selectedFile); form.append('confidence',Number($('#test-confidence').value)/100); form.append('stage',$('#test-stage').value);
  try {
    testResult = await api('/api/test-image',{method:'POST',form});
    currentImageMode = 'annotated'; renderTest(); await refreshEvents();
  } catch (error) { $('#test-error').textContent = error.message; $('#test-error').hidden = false; throw error; }
  finally { $('#analyze-button').innerHTML = 'Analyze image <svg><use href="#i-arrow"/></svg>'; }
}));
function renderTest() {
  if (!testResult) return;
  $('#test-preview').src = currentImageMode === 'original' ? originalURL : testResult.image_url;
  $('#image-tabs').hidden = false; $('#test-result').hidden = false;
  $$('[data-image-mode]').forEach(button => button.classList.toggle('active',button.dataset.imageMode === currentImageMode));
  $('#test-result-title').textContent = testResult.possible_failure_count ? 'Possible failure · inspect the print' : testResult.count ? 'Advisory / unconfirmed findings' : 'No target defects detected';
  $('#test-time').textContent = `${testResult.inference_ms} MS`;
  $('#test-detections').innerHTML = testResult.detections.map(item => `<div class="detection-row"><span><i class="signal-dot ${item.class}"></i>${escapeHTML(item.class)} · ${escapeHTML((item.assessment || 'possible').replaceAll('_',' '))}</span><strong>${Math.round(item.confidence*100)}%</strong></div><p class="field-help">${escapeHTML((item.evidence || []).map(d => `${d.model} ${Math.round(d.confidence*100)}%`).join(' · '))}${item.reason ? ' — '+escapeHTML(item.reason) : ''}</p>`).join('');
  $('#download-image').href = testResult.image_url;
}
$$('[data-image-mode]').forEach(button => button.addEventListener('click',() => { currentImageMode = button.dataset.imageMode; renderTest(); }));
$('#download-result').addEventListener('click',() => {
  if (!testResult) return;
  const url = URL.createObjectURL(new Blob([JSON.stringify(testResult,null,2)],{type:'application/json'}));
  const link = document.createElement('a'); link.href=url; link.download='printwatch-analysis.json'; link.click(); setTimeout(() => URL.revokeObjectURL(url),1000);
});
$$('[data-filter]').forEach(button => button.addEventListener('click',() => { eventFilter = button.dataset.filter; $$('[data-filter]').forEach(b => b.classList.toggle('active',b===button)); renderEvents(); }));
$('#snapshot-close').addEventListener('click',() => $('#snapshot-dialog').close());

function populateSettings(settings) {
  const f = $('#settings-form').elements;
  f.host.value = settings.printer.host; f.serial.value = settings.printer.serial; f.access_code.value = '';
  f.connection_mode.value = settings.printer.connection_mode || 'lan';
  f.access_code.placeholder = settings.printer.has_access_code ? 'Saved · leave blank to keep' : 'Enter LAN access code';
  $('#access-code-help').textContent = settings.printer.has_access_code ? settings.printer.access_code_valid===false ? 'The saved code is not 8 characters. Replace it with the current LAN code on the printer’s WLAN / LAN Only screen.' : 'Your 8-character LAN code is saved locally. Leave blank to keep it.' : 'Enter the 8-character LAN access code from the printer’s WLAN / LAN Only screen.';
  f.verify_tls.checked = settings.printer.verify_tls;
  f.auto_connect.checked = settings.printer.auto_connect ?? true;
  f.auto_start.checked = settings.camera.auto_start ?? true;
  f.camera_kind.value = settings.camera.kind; f.camera_url.value = settings.camera.url; f.usb_index.value = settings.camera.usb_index;
  const browserDevice = $('#browser-device');
  const deviceId = settings.camera.browser_device_id || '';
  if (deviceId && ![...browserDevice.options].some(option => option.value === deviceId)) browserDevice.add(new Option(settings.camera.browser_device_label || 'Saved webcam',deviceId));
  browserDevice.value = deviceId;
  const d = settings.detection;
  f.engine.value = d.engine || 'ensemble'; f.obico_confidence.value = Math.round((d.obico_confidence ?? .4)*100);
  ['tiled','require_agreement','first_layer_guard'].forEach(key => f[key].checked = d[key] ?? true);
  ['consecutive_frames','minimum_seconds','interval_seconds','warmup_seconds','image_size','device'].forEach(key => f[key].value = d[key]);
  f.confidence.value = Math.round(d.confidence*100); f.pause_confidence.value = Math.round(d.pause_confidence*100);
  ['spaghetti','stringing','zits'].forEach(name => f[`pause_${name}`].checked = d.pause_classes.includes(name));
  f.roi_enabled.checked = !!d.roi;
  ['roi_x1','roi_y1','roi_x2','roi_y2'].forEach((name,i) => f[name].value = Math.round((d.roi || [0,0,1,1])[i]*100));
  $('#roi-fields').hidden = !d.roi;
  updateCameraFields();
  if (typeof updateConnectionFields === 'function') updateConnectionFields();
}
function readSettings() {
  const f = $('#settings-form').elements;
  return {printer:{auto_connect:f.auto_connect.checked,connection_mode:f.connection_mode.value,host:f.host.value.trim(),serial:f.serial.value.trim(),access_code:f.access_code.value.trim(),verify_tls:f.verify_tls.checked},
    camera:{auto_start:f.auto_start.checked,kind:f.camera_kind.value,url:f.camera_url.value.trim(),usb_index:Number(f.usb_index.value),browser_device_id:$('#browser-device').value,browser_device_label:$('#browser-device').selectedOptions[0]?.textContent || ''},
    detection:{auto_arm:$('#auto-arm-always').checked,engine:f.engine.value,tiled:f.tiled.checked,obico_confidence:Number(f.obico_confidence.value)/100,require_agreement:f.require_agreement.checked,first_layer_guard:f.first_layer_guard.checked,confidence:Number(f.confidence.value)/100,pause_confidence:Number(f.pause_confidence.value)/100,
      consecutive_frames:Number(f.consecutive_frames.value),minimum_seconds:Number(f.minimum_seconds.value),interval_seconds:Number(f.interval_seconds.value),warmup_seconds:Number(f.warmup_seconds.value),
      pause_classes:['spaghetti','stringing','zits'].filter(name => f[`pause_${name}`].checked),image_size:Number(f.image_size.value),device:f.device.value,
      roi:f.roi_enabled.checked ? ['roi_x1','roi_y1','roi_x2','roi_y2'].map(name => Number(f[name].value)/100) : null}};
}
function updateCameraFields() {
  const kind = $('#camera-kind').value;
  $('#camera-url-field').hidden = !['snapshot','stream'].includes(kind);
  $('#camera-usb-field').hidden = kind !== 'usb';
  $('#browser-device-field').hidden = kind !== 'browser';
  $('#camera-description').textContent = {
    bambu:'Works while the P1S stays in Cloud mode. The camera uses its local IP and access code on port 6000; keep this Mac on the same network. Use Find printer IP if the address is missing or changes. Close other camera viewers if the feed will not open.',
    usb:'A webcam connected to the Mac or Raspberry Pi running Printwatch. On Mac, allow camera access for Codex/Terminal/Python in System Settings → Privacy & Security → Camera. The camera retries after permission is granted. Browser camera is another option for your MacBook camera.',
    browser:'Choose a webcam attached to this browser’s device. Keep this tab open and the device awake. Closing or suspending the tab stops camera frames and disarms auto-pause.',
    snapshot:'An HTTP(S) URL returning one JPEG/PNG image, such as an IP camera snapshot endpoint. Images are fetched once per second. Use the camera’s snapshot URL, not its web interface.',
    stream:'A direct MJPEG or RTSP(S) stream URL from an IP camera. Frames are read on this machine and analyzed at your configured interval. Use a lower resolution substream for a Raspberry Pi.'
  }[kind];
  $('#settings-form').elements.camera_url.placeholder = kind === 'stream' ? 'rtsp://192.168.1.50:554/stream1' : 'http://192.168.1.50/snapshot.jpg';
}
$('#camera-kind').addEventListener('change',updateCameraFields);
$('#roi-enabled').addEventListener('change',event => $('#roi-fields').hidden = !event.target.checked);
$('#settings-form').addEventListener('submit',event => {
  event.preventDefault();
  withBusy($('#save-settings'),async () => {
    settingsDirty = true;
    await saveSettings(); toast('Settings saved on this machine.'); await refreshEvents();
  });
});
function markSettingsDirty() {
  if (!settingsLoaded) return;
  settingsDirty = true; settingsRevision++;
  clearTimeout(settingsSaveTimer);
  $('#settings-save-status').textContent = currentState?.monitor.running ? 'Changes pending · stop monitoring to save' : 'Saving changes…';
  if (!currentState?.monitor.running) settingsSaveTimer = setTimeout(() => saveSettings().catch(error => { $('#settings-save-status').textContent = `Not saved: ${error.message}`; }),700);
}
async function saveSettings() {
  clearTimeout(settingsSaveTimer);
  if (settingsSave) await settingsSave;
  if (!settingsDirty) return;
  if (currentState?.monitor.running) throw new Error('Stop monitoring to save your changes.');
  if (!$('#settings-form').reportValidity()) throw new Error('Complete the highlighted settings fields.');
  const revision = settingsRevision;
  const values = readSettings();
  if (values.detection.pause_confidence < values.detection.confidence) throw new Error('Pause confidence must be at least the detection confidence.');
  settingsSave = api('/api/settings',{method:'PUT',body:values});
  try {
    const saved = await settingsSave;
    currentState.settings = saved;
    if (revision === settingsRevision) { settingsDirty = false; populateSettings(saved); }
    $('#settings-save-status').textContent = settingsDirty ? 'Saving changes…' : 'All changes saved on this machine';
  } finally { settingsSave = null; }
  if (settingsDirty) await saveSettings();
}
$('#settings-form').addEventListener('input',markSettingsDirty);
$('#settings-form').addEventListener('change',markSettingsDirty);
$('#connect-printer').addEventListener('click',() => withBusy($('#connect-printer'),async () => { await saveSettings(); toast(`Connecting to your P1S through ${currentState.settings.printer.connection_mode === 'cloud' ? 'Bambu Cloud' : 'LAN'}…`); await api('/api/printer/connect',{method:'POST'}); toast('Printer connected. Waiting for live status.'); }));
$('#discover-printer').addEventListener('click',() => withBusy($('#discover-printer'),async () => {
  await saveSettings(); toast('Finding your selected P1S on this network…');
  const saved = await api('/api/camera/discover',{method:'POST'});
  currentState.settings = saved; populateSettings(saved);
  toast('Printer IP found and saved. Cloud mode is unchanged.');
}));
$('#stop-for-settings').addEventListener('click',() => withBusy($('#stop-for-settings'),async () => { await api('/api/monitor/stop',{method:'POST'}); stopWebcam(); toast('Monitoring stopped. You can save settings.'); }));

async function openWebcam() {
  if (webcamStream) return;
  if (webcamOpening) return webcamOpening;
  if (!navigator.mediaDevices?.getUserMedia) throw new Error('Camera access requires localhost or HTTPS. Open this address in Safari or Chrome and allow its camera request.');
  const device = $('#browser-device').value;
  webcamOpening = (async () => {
    try {
      const constraints = {width:{ideal:1280},height:{ideal:720}};
      try { webcamStream = await navigator.mediaDevices.getUserMedia({video:{...constraints,...(device ? {deviceId:{exact:device}}:{})},audio:false}); }
      catch (error) {
        if (!device || !['OverconstrainedError','NotFoundError'].includes(error.name)) throw error;
        webcamStream = await navigator.mediaDevices.getUserMedia({video:constraints,audio:false});
        toast('The saved webcam is unavailable. Using the default camera.');
      }
      $('#browser-video').srcObject = webcamStream;
      await $('#browser-video').play();
      await listWebcams();
      const active = webcamStream.getVideoTracks()[0]?.getSettings().deviceId;
      if (active && [...$('#browser-device').options].some(option => option.value === active)) {
        $('#browser-device').value = active;
        if (!currentState?.monitor.running) { markSettingsDirty(); await saveSettings(); }
      }
    } catch (error) {
      stopWebcam();
      const detail = error.name === 'NotAllowedError' ? 'Camera permission was denied. Allow this site’s camera and enable Camera for this browser under macOS System Settings → Privacy & Security. Try Safari or Chrome if the in-app browser cannot request permission.' : error.name === 'NotReadableError' ? 'Camera is busy or blocked by macOS. Close other camera apps and check Camera permission.' : error.message;
      throw new Error(`Cannot open webcam: ${detail}`);
    }
  })();
  try { await webcamOpening; } finally { webcamOpening = null; }
}
async function listWebcams() {
  const devices = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === 'videoinput');
  const select = $('#browser-device'); const previous = select.value;
  select.replaceChildren(new Option('Default camera',''),...devices.map((device,i) => new Option(device.label || `Camera ${i+1}`,device.deviceId)));
  if (devices.some(d => d.deviceId === previous)) select.value = previous;
}
$('#refresh-cameras').addEventListener('click',() => withBusy($('#refresh-cameras'),async () => { const existed = !!webcamStream; await openWebcam(); if (!existed) stopWebcam(); toast('Camera access allowed. Select your webcam above.'); }));
function stopWebcam() {
  clearInterval(webcamTimer); webcamTimer = null;
  webcamStream?.getTracks().forEach(track => track.stop()); webcamStream = null;
  $('#browser-video').srcObject = null;
}
function startWebcamFrames() {
  clearInterval(webcamTimer);
  const send = async () => {
    if (webcamBusy || !webcamStream || $('#browser-video').readyState < 2) return;
    webcamBusy = true;
    try {
      const video=$('#browser-video'), canvas=$('#browser-canvas');
      const scale=Math.min(1,1280/video.videoWidth); canvas.width=Math.round(video.videoWidth*scale); canvas.height=Math.round(video.videoHeight*scale);
      canvas.getContext('2d').drawImage(video,0,0,canvas.width,canvas.height);
      const blob=await new Promise(resolve => canvas.toBlob(resolve,'image/jpeg',.88));
      if (blob) { const form=new FormData(); form.append('file',blob,'camera.jpg'); await api('/api/camera/frame',{method:'POST',form}); }
    } catch (error) { if (currentState?.monitor.running) { $('#monitor-error').textContent = `Webcam frame upload failed: ${error.message}`; $('#monitor-error').hidden = false; } }
    finally { webcamBusy=false; }
  };
  send(); webcamTimer=setInterval(send,1000);
}
$('#browser-reconnect').addEventListener('click',() => withBusy($('#browser-reconnect'),async () => { await openWebcam(); startWebcamFrames(); toast('Browser camera reconnected. Re-arm auto-pause when ready.'); }));

let audioContext;
function beep() {
  try {
    audioContext ||= new (window.AudioContext || window.webkitAudioContext)();
    audioContext.resume();
    const oscillator=audioContext.createOscillator(), gain=audioContext.createGain(); oscillator.connect(gain); gain.connect(audioContext.destination);
    oscillator.frequency.value=740; gain.gain.setValueAtTime(.08,audioContext.currentTime); gain.gain.exponentialRampToValueAtTime(.001,audioContext.currentTime+.5); oscillator.start(); oscillator.stop(audioContext.currentTime+.5);
  } catch { /* Browser audio restrictions do not affect monitoring. */ }
}
$('#sound-enabled').checked=localStorage.getItem('printwatch-sound')!=='false';
$('#sound-enabled').addEventListener('change',event => { localStorage.setItem('printwatch-sound',event.target.checked); if(event.target.checked) beep(); });
$('#enable-notifications').addEventListener('click',async () => {
  if (!('Notification' in window)) { toast('Desktop notifications are unavailable in this browser.',true); return; }
  const permission=await Notification.requestPermission(); localStorage.setItem('printwatch-notifications',permission==='granted');
  $('#notification-status').textContent=permission==='granted'?'Desktop alerts enabled while this dashboard is open.':'Notifications were not allowed. You can change this in browser settings.';
});
function updateClock() { $('#clock').textContent = new Date().toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'}); }
window.addEventListener('beforeunload',stopWebcam);
showView(); updateClock(); refresh(); refreshEvents();
setInterval(updateClock,1000); setInterval(refresh,2000); setInterval(refreshEvents,6000);

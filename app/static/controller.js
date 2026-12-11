'use strict';

// Presentation only. All operational state and actions come from the existing
// app.js client; this module owns no connection, subscription or polling loop.
const controllerTemperatureSamples=[];
const controllerRenderSignatures=new Map();
const controllerTemperatureWindow=20*60*1000;
let controllerTemperaturePrinter='';
let controllerLastTemperatureAt=0;
let controllerLastState=null;
let controllerBackendAvailable=false;
let controllerQueueLoading=false;
let controllerQueueLoaded=false;
let controllerPendingFocus=null;
let controllerFocusGeneration=0;

const controllerElement=id=>document.getElementById(id);
const controllerFinite=value=>typeof value==='number' && Number.isFinite(value);
const controllerNumber=value=>controllerFinite(value)?value:null;
const controllerEscape=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const controllerIcon=name=>`<svg aria-hidden="true"><use href="/static/controller-icons.svg#${name}"/></svg>`;

function controllerText(id,value,title){
  const element=controllerElement(id);if(!element)return;
  const text=String(value??'—');
  if(element.textContent!==text)element.textContent=text;
  if(title!==undefined)element.title=title;
}

function controllerHTML(id,html){
  if(controllerRenderSignatures.get(id)===html)return;
  const element=controllerElement(id);if(!element)return;
  element.innerHTML=html;controllerRenderSignatures.set(id,html);
}

function controllerStatus(id,value,kind){
  controllerText(id,value);
  const element=controllerElement(id);if(!element)return;
  element.dataset.status=kind;
  element.classList.toggle('good',kind==='good');
  element.classList.toggle('warning',kind==='warning');
  element.classList.toggle('offline',kind==='offline');
}

function controllerDuration(seconds){
  if(!controllerFinite(seconds)||seconds<0)return '—';
  const whole=Math.floor(seconds),hours=Math.floor(whole/3600),minutes=Math.floor(whole%3600/60);
  return hours?`${hours}h ${minutes}m`:minutes?`${minutes}m ${whole%60}s`:`${whole}s`;
}

function controllerLabel(value){
  if(typeof value!=='string'||!value)return '—';
  return ({RUNNING:'Printing',PAUSE:'Paused',FINISH:'Finished',IDLE:'Idle',FAILED:'Failed',PREPARE:'Preparing',SLICING:'Preparing',UNKNOWN:'Waiting for status'})[value] || value.replaceAll('_',' ').toLowerCase().replace(/\b\w/g,c=>c.toUpperCase());
}

function controllerRows(rows){
  return rows.map(([name,value])=>`<div class="data-row"><dt>${controllerEscape(name)}</dt><dd${value==='—'?' class="unavailable"':''}>${controllerEscape(value)}</dd></div>`).join('');
}

function controllerDevStatus(state){
  const control=state.printer?.control || {};
  // A working LAN connection/manual_allowed does not reveal the physical
  // Developer Mode switch. Only the explicit reported authorization bit does.
  if(control.evidence!=='fun')return {text:'Dev mode not reported',kind:'neutral'};
  return control.signature_required===false?{text:'Dev mode enabled',kind:'good'}:
    control.signature_required===true?{text:'Signed controls required',kind:'warning'}:{text:'Dev mode not reported',kind:'neutral'};
}

function controllerPrintMetadata(state){
  const printer=state.printer || {},reported=printer.telemetry?.reported || {};
  const records=typeof printLibrary!=='undefined'?printLibrary:[];
  const basename=value=>typeof value==='string'?value.replaceAll('\\','/').split('/').pop():'';
  const candidates=records.filter(file=>!file.needs_slicing && (file.filename===printer.filename ||
    (file.staged?.path && reported.gcode_file && basename(file.staged.path)===basename(reported.gcode_file))));
  const file=candidates.length===1?candidates[0]:null;
  const platePath=typeof reported.gcode_file==='string'?reported.gcode_file.match(/(?:^|\/)plate_([1-9]\d*)\.gcode$/):null;
  const plate=file?.plates?.length===1?file.plates[0]:platePath?file?.plates?.find(item=>item.number===Number(platePath[1])):null;
  const rawHeight=reported.layer_height;
  const layerHeight=controllerFinite(rawHeight)&&rawHeight>0&&rawHeight<=5?rawHeight:null;
  return {plate,layerHeight,weight:controllerNumber(plate?.weight_g),elapsed:controllerNumber(printer.elapsed_seconds)};
}

function controllerRecordTemperature(state,now){
  const printer=state.printer || {},identity=`${state.settings?.printer?.connection_mode}:${state.settings?.printer?.serial}:${state.settings?.printer?.host}`;
  if(identity!==controllerTemperaturePrinter){
    controllerTemperaturePrinter=identity;controllerTemperatureSamples.length=0;controllerLastTemperatureAt=0;
  }
  if(printer.fresh&&now-controllerLastTemperatureAt<1500)return;
  const sensor=value=>controllerFinite(value)&&value>=0&&value<=500?value:null;
  const sample={at:now,nozzle:printer.fresh?sensor(printer.nozzle_temp):null,
    bed:printer.fresh?sensor(printer.bed_temp):null,chamber:printer.fresh?sensor(printer.telemetry?.hardware?.chamber_temperature_c):null};
  const previous=controllerTemperatureSamples.at(-1);
  if(sample.nozzle!==null||sample.bed!==null||sample.chamber!==null||(previous&&(previous.nozzle!==null||previous.bed!==null||previous.chamber!==null))){
    controllerTemperatureSamples.push(sample);controllerLastTemperatureAt=now;
  }
  while(controllerTemperatureSamples.length>720 || controllerTemperatureSamples[0]?.at<now-controllerTemperatureWindow)controllerTemperatureSamples.shift();
}

function controllerTemperatureChart(state,now){
  const chart=controllerElement('temperature-chart');if(!chart)return;
  const bounds=chart.getBoundingClientRect();
  const width=Math.max(180,Math.round(bounds.width || chart.parentElement?.clientWidth || 300));
  const height=Math.max(100,Math.round(bounds.height || 132));
  const left=32,right=7,top=8,bottom=23,plotWidth=width-left-right,plotHeight=height-top-bottom;
  chart.setAttribute('viewBox',`0 0 ${width} ${height}`);chart.setAttribute('role','img');
  const samples=controllerTemperatureSamples,valid=samples.filter(sample=>sample.nozzle!==null||sample.bed!==null||sample.chamber!==null);
  if(!valid.length){
    controllerHTML('temperature-chart',`<text x="${width/2}" y="${height/2}" text-anchor="middle" fill="#77798d" font-size="10">Waiting for live readings</text>`);
    controllerText('temperature-history-note','History starts with live readings in this browser.');return;
  }
  const start=samples[0].at,end=Math.max(now,start+1000),span=end-start;
  const maximum=Math.max(300,...valid.flatMap(sample=>[sample.nozzle,sample.bed,sample.chamber].filter(value=>value!==null)));
  const ceiling=Math.ceil(maximum/50)*50;
  const x=time=>left+Math.max(0,Math.min(1,(time-start)/span))*plotWidth;
  const y=value=>top+plotHeight-(value/ceiling)*plotHeight;
  let markup='<title>Observed nozzle and bed temperatures during this browser session. Gaps indicate unavailable telemetry.</title>';
  for(let tick=0;tick<=ceiling;tick+=50){
    const position=y(tick).toFixed(1);
    markup+=`<line x1="${left}" y1="${position}" x2="${width-right}" y2="${position}" stroke="#292a38" stroke-width="1" stroke-dasharray="2 4"/><text x="${left-8}" y="${Number(position)+3}" text-anchor="end" fill="#828397" font-size="10">${tick}°</text>`;
  }
  const timeTicks=width<360?2:4;
  for(let tick=0;tick<=timeTicks;tick++){
    const seconds=Math.floor(span/1000*tick/timeTicks),label=seconds<60?`${seconds}s`:`${Math.floor(seconds/60)}m${seconds%60?` ${seconds%60}s`:''}`;
    markup+=`<text x="${(left+plotWidth*tick/timeTicks).toFixed(1)}" y="${height-6}" text-anchor="${tick===0?'start':tick===timeTicks?'end':'middle'}" fill="#828397" font-size="10">${label}</text>`;
  }
  for(const [key,color] of [['nozzle','#fa825e'],['bed','#bac8c1'],['chamber','#b7c99f']]){
    let path='',previous=null,count=0,lastPoint=null;
    for(const sample of samples){
      const value=sample[key];
      if(value===null){previous=null;continue;}
      const connected=previous && sample.at-previous.at<=6500;
      path+=`${connected?'L':'M'}${x(sample.at).toFixed(1)},${y(value).toFixed(1)} `;
      previous=sample;count++;lastPoint=sample;
    }
    if(path)markup+=`<path d="${path}" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>`;
    if(count===1&&lastPoint)markup+=`<circle cx="${x(lastPoint.at).toFixed(1)}" cy="${y(lastPoint[key]).toFixed(1)}" r="2.5" fill="${color}"/>`;
  }
  chart.setAttribute('viewBox',`0 0 ${width} ${height}`);chart.setAttribute('role','img');
  controllerHTML('temperature-chart',markup);
  controllerText('temperature-history-note',`${state.printer.fresh?'Observed this session':'Telemetry stale · history paused'} · ${controllerDuration(Math.max(0,(valid.at(-1).at-valid[0].at)/1000))} of readings`);
}

function controllerFans(state,backend=true){
  const fans=state.printer.telemetry?.fans || {},fresh=state.printer.fresh&&backend;
  const markup=[['part','Part fan','#fa825e'],['auxiliary','Aux fan','#bac8c1'],['chamber','Chamber fan','#a6bea2']].map(([key,label,color])=>{
    const value=controllerFinite(fans[key])?Math.max(0,Math.min(100,Math.round(fans[key]))):null;
    return `<div class="controller-fan${fresh?'':' stale'}"${fresh?'':' title="Last reported reading; live telemetry is unavailable."'}><div class="fan-gauge" style="--fan-progress:${value??0}%;--fan-color:${color}" aria-label="${label}: ${value===null?'unavailable':`${value} percent`}"><span>${controllerIcon('fan')}</span></div><strong>${value===null?'—':`${value}%`}</strong><small>${label}</small></div>`;
  }).join('');
  controllerHTML('dashboard-fans',markup);
}

function controllerDeviceStatus(state,backend=true){
  const printer=state.printer || {},ams=printer.telemetry?.ams || {},health=printer.telemetry?.health || {};
  const connected=!!printer.fresh&&backend,cameraLive=!!state.camera?.fresh&&!!state.monitor?.running&&backend;
  const rows=[
    ['printer','Printer',!backend?'Last known status':!connected?printer.connected?'Status stale':'Disconnected':health.issue_count?`${health.issue_count} reported issue${health.issue_count===1?'':'s'}`:controllerLabel(printer.state),connected&&!health.issue_count?'good':connected?'warning':'offline'],
    ['package','AMS',ams.units?.length?`${ams.units.length} ${connected?'connected':'last reported'}`:backend?'No AMS reported':'Status unavailable',connected&&ams.units?.length?'good':'offline'],
    ['camera','Camera',!backend?'Status unavailable':cameraLive?'Streaming':state.camera?.error?'Connection error':state.monitor?.running?'Waiting for frames':'Standby',cameraLive?'good':state.camera?.error?'warning':'offline'],
    ['network','Printer connection',!backend?'Status unavailable':connected?printer.connection_mode==='cloud'?'Cloud MQTT':'Local LAN MQTT':printer.connected?'Reconnecting status':'Disconnected',connected?'good':'offline'],
    ['server','Backend',backend?'Connected':'Unavailable',backend?'good':'offline']
  ];
  controllerHTML('dashboard-device-status',rows.map(([icon,label,value,kind])=>`<div class="controller-status-row"><span class="status-symbol ${kind}">${controllerIcon(kind==='good'?'check':kind==='warning'?'circle-alert':icon)}</span><span>${controllerEscape(label)}</span><strong>${controllerEscape(value)}</strong></div>`).join(''));
}

function renderControllerQueue(){
  const mount=controllerElement('prepared-queue-list');if(!mount)return;
  const files=(typeof printLibrary!=='undefined'?printLibrary:[]).filter(file=>!file.needs_slicing);
  if(controllerQueueLoading&&!files.length){
    controllerHTML('prepared-queue-list','<div class="controller-empty" role="status">Loading your prepared files…</div>');return;
  }
  if(!files.length){
    controllerHTML('prepared-queue-list','<div class="controller-empty">No sliced files prepared yet.<span>Import a sliced file in Files &amp; Storage to prepare its plate and material mapping.</span><a class="button small" href="#files">Open Files &amp; Storage</a></div>');return;
  }
  const printer=controllerLastState?.settings?.printer;
  const markup=files.slice().sort((a,b)=>Number(!!b.staged)-Number(!!a.staged) || b.created_at-a.created_at).map(file=>{
    const staged=!!file.staged&&!!printer&&file.staged.host===printer.host&&file.staged.serial===printer.serial;
    const label=staged?'Sent to selected printer':file.staged?'Sent to another printer':'Local sliced file';
    return `<article class="controller-queue-row"><span class="queue-file-icon">${controllerIcon('file-code')}</span><div class="queue-file-info"><strong>${controllerEscape(file.filename)}</strong><small>${(file.size/1024/1024).toFixed(2)} MB · ${file.plates?.length??0} plate${file.plates?.length===1?'':'s'}</small></div><span class="queue-file-state${staged?' good':''}">${label}</span><a class="button small" href="#files" data-controller-file="${controllerEscape(file.id)}">Review &amp; prepare ${controllerIcon('arrow-up-right')}</a></article>`;
  }).join('');
  controllerHTML('prepared-queue-list',markup);
}

async function refreshControllerQueue(fetchLatest=false){
  if(fetchLatest&&typeof refreshPrintFiles==='function'&&!controllerQueueLoading){
    controllerQueueLoading=true;renderControllerQueue();
    try{await refreshPrintFiles(true);controllerQueueLoaded=true;}
    finally{controllerQueueLoading=false;renderControllerQueue();}
  }else renderControllerQueue();
}

function renderController(state){
  if(!state?.printer||!state?.settings)return;
  document.body.classList.remove('controller-loading');
  controllerLastState=state;controllerBackendAvailable=true;
  const printer=state.printer,settings=state.settings.printer,data=printer.telemetry || {},hardware=data.hardware || {},ams=data.ams || {};
  const cloudPrinter=state.cloud?.printers?.find(item=>item.serial===settings.serial);
  const name=cloudPrinter?.name || 'Bambu Lab P1S';
  const transport=settings.connection_mode==='cloud'?'Cloud':'LAN';
  controllerText('controller-printer-name',name);
  controllerStatus('controller-online',printer.fresh?`Online (${transport})`:printer.connected?'Status stale':'Offline',printer.fresh?'good':printer.connected?'warning':'offline');
  controllerText('controller-connection',`${transport} MQTT`,'Connection used by this app. This does not change the printer’s network mode.');
  const developer=controllerDevStatus(state);controllerStatus('controller-dev-status',developer.text,developer.kind);
  controllerElement('controller-connection-dot')?.classList.toggle('good',!!printer.fresh);
  controllerText('sidebar-current-state',printer.fresh?`${controllerLabel(printer.state)} · ${transport}`:printer.connected?'Waiting for status':'Disconnected');
  controllerText('sidebar-ip',settings.host || 'Not configured');
  controllerText('bottom-state',printer.fresh?controllerLabel(printer.state):printer.connected?'Status stale':'Offline');
  const progress=printer.fresh&&controllerFinite(printer.progress)?Math.max(0,Math.min(100,printer.progress)):null;
  controllerText('bottom-progress',progress===null?'—':`${Math.round(progress)}%`);
  controllerText('bottom-remaining',printer.fresh&&controllerFinite(printer.remaining_minutes)?`${controllerDuration(printer.remaining_minutes*60)} remaining`:'Time unavailable');
  controllerText('bottom-connection',printer.fresh?`${transport} connected`:printer.connected?'Refreshing status':'Disconnected');
  controllerText('bottom-storage',hardware.sd_card_present===true?(printer.fresh?'SD card present':'SD last reported'):hardware.sd_card_present===false?'No SD card':'SD status unavailable');
  controllerText('bottom-temp',controllerFinite(hardware.chamber_temperature_c)?`${hardware.chamber_temperature_c.toFixed(0)}°C`:'Chamber —');
  const bottomBar=controllerElement('bottom-progress-bar');if(bottomBar)bottomBar.style.width=`${progress??0}%`;
  const metadata=controllerPrintMetadata(state);
  controllerText('active-print-kicker',printer.fresh?'CURRENT PRINT':'LAST REPORTED PRINT');
  if(!printer.fresh && printer.filename && printer.filename!=='No active print')controllerText('job-filename',printer.filename,printer.filename);
  const layer=controllerFinite(printer.layer)?printer.layer:null,total=controllerFinite(printer.total_layers)?printer.total_layers:null;
  const layers=layer===null?'—':`${layer} / ${total??'—'}`;
  const material=ams.active_filament?.material || metadata.plate?.materials?.map(item=>item.type).filter(Boolean).join(', ') || '—';
  controllerText('dashboard-material',material);
  controllerText('dashboard-layer-height',metadata.layerHeight===null?'—':`${metadata.layerHeight.toFixed(2)} mm`);
  controllerText('dashboard-weight',metadata.weight===null?'—':`${metadata.weight.toFixed(1)} g`,metadata.weight===null?'Material usage is not reported for this print.':'Estimate from the matching sliced plate.');
  controllerText('dashboard-elapsed',controllerDuration(metadata.elapsed),'Shown only when the backend reports elapsed print time.');
  controllerText('dashboard-layers',`Layer ${layers}`);
  if(!printer.fresh)controllerText('studio-job-state',`Last reported · ${controllerLabel(printer.state)}${controllerFinite(printer.progress)?` · ${printer.progress}%`:''}`);
  const temperature=(value,unit=true)=>controllerFinite(value)?`${Math.round(value)}${unit?'°C':''}`:'—';
  controllerText('temp-nozzle',temperature(printer.nozzle_temp));controllerText('temp-nozzle-target',temperature(printer.nozzle_target));
  controllerText('temp-bed',temperature(printer.bed_temp));controllerText('temp-bed-target',temperature(printer.bed_target));
  controllerText('temp-chamber',temperature(hardware.chamber_temperature_c));
  controllerStatus('temperature-live-state',printer.fresh?'Live':printer.connected||controllerFinite(printer.nozzle_temp)||controllerFinite(printer.bed_temp)?'Last reported':'Offline',printer.fresh?'good':'warning');
  const liveChip=controllerElement('temperature-live-state')?.closest('.live-chip');if(liveChip)liveChip.classList.toggle('stale',!printer.fresh);
  const now=Date.now();controllerRecordTemperature(state,now);
  if(typeof activeView==='undefined'||activeView==='monitor')controllerTemperatureChart(state,now);
  controllerFans(state);
  controllerHTML('dashboard-print-info',controllerRows([
    ['Current layer',layers],['Layer height',metadata.layerHeight===null?'—':`${metadata.layerHeight.toFixed(2)} mm`],
    ['Elapsed time',controllerDuration(metadata.elapsed)],['Material estimate',metadata.weight===null?'—':`${metadata.weight.toFixed(1)} g`],
    ['Material',material],['Stage',data.stage?.name || '—']
  ]));
  controllerDeviceStatus(state);
  const resolution=state.camera?.resolution;
  controllerText('controller-camera-resolution',Array.isArray(resolution)&&resolution.length===2&&resolution.every(controllerFinite)?`${resolution[0]} × ${resolution[1]}`:'Resolution unavailable');
  controllerText('dashboard-ams-status',ams.units?.length?`${ams.units.length} AMS ${printer.fresh?'connected':'last reported'}`:'No AMS reported');
  const warnings=state.errors?.unacknowledged_count ?? (typeof eventsCache!=='undefined'?eventsCache.filter(event=>['error','warning','detection'].includes(event.kind)).length:0);
  controllerText('controller-notifications-count',warnings>99?'99+':String(warnings));
  const noticeCount=controllerElement('controller-notifications-count');if(noticeCount)noticeCount.hidden=!warnings;
  controllerHTML('network-details',controllerRows([
    ['Configured printer IP',settings.host || '—'],['Connection',printer.fresh?'Connected':printer.connected?'Status stale':'Disconnected'],
    ['Transport',`${transport} MQTT · TLS port 8883`],['Authorization status',developer.text],
    ['Certificate verification',settings.connection_mode==='cloud'?'Enabled for Cloud TLS':settings.verify_tls?'Enabled':'Disabled for local printer certificate'],
    ['Wi-Fi signal',hardware.wifi_signal || '—'],['Status age',controllerFinite(printer.status_age_seconds)?`${printer.status_age_seconds} s`:'—'],
    ['Firmware',printer.control?.firmware || hardware.modules?.find(module=>module.name==='ota')?.firmware || '—'],
    ['Camera',state.camera?.error?'Connection error':state.monitor?.running&&state.camera?.fresh?'Live':state.monitor?.running?'Waiting for frames':'Standby'],
    ['Backend','Connected · local API']
  ]));
  const quickLight=controllerElement('quick-light');if(quickLight){quickLight.disabled=!printer.fresh;quickLight.title=hardware.chamber_light==='on'?'Turn chamber light off':'Turn chamber light on';quickLight.setAttribute('aria-pressed',String(hardware.chamber_light==='on'));}
  const snapshot=controllerElement('camera-snapshot');if(snapshot)snapshot.disabled=!(state.camera?.fresh&&state.monitor?.running&&state.result&&Number.isFinite(state.monitor.result_age_seconds)&&state.monitor.result_age_seconds<=10);
  renderControllerQueue();
}

function renderControllerOffline(){
  document.body.classList.remove('controller-loading');
  controllerElement('controller-connection-dot')?.classList.remove('good');
  controllerBackendAvailable=false;
  const lastSample=controllerTemperatureSamples.at(-1),now=Date.now();
  if(lastSample&&(lastSample.nozzle!==null||lastSample.bed!==null||lastSample.chamber!==null))controllerTemperatureSamples.push({at:now,nozzle:null,bed:null,chamber:null});
  while(controllerTemperatureSamples.length>720||controllerTemperatureSamples[0]?.at<now-controllerTemperatureWindow)controllerTemperatureSamples.shift();
  controllerStatus('controller-online','Backend offline','offline');controllerText('sidebar-current-state','Status unavailable');
  controllerText('bottom-state','Backend unavailable');controllerText('bottom-connection','Disconnected from app');
  controllerText('bottom-remaining','Time unavailable');
  controllerStatus('temperature-live-state','Last reported','warning');
  const liveChip=controllerElement('temperature-live-state')?.closest('.live-chip');if(liveChip)liveChip.classList.add('stale');
  const units=controllerLastState?.printer.telemetry?.ams?.units;
  controllerText('dashboard-ams-status',units?.length?`${units.length} AMS last reported`:'AMS status unavailable');
  controllerText('temperature-history-note','Temperature history paused · backend unavailable');
  for(const id of ['quick-light','camera-snapshot','pause-button','resume-button','cancel-button','light-on','light-off',
    'studio-pause','studio-resume','studio-cancel','studio-home','studio-light-on','studio-light-off',
    'studio-filament-save','studio-ams-save','studio-nozzle-save','send-print-file','start-print-file','refresh-sd-files']){
    const element=controllerElement(id);if(element)element.disabled=true;
  }
  document.querySelectorAll('[data-device-action],[data-jog],[data-extrude],[data-material-action],[data-camera-action]').forEach(button=>button.disabled=true);
  if(!controllerLastState?.monitor?.armed){const arm=controllerElement('arm-button');if(arm)arm.disabled=true;}
  if(controllerLastState){controllerDeviceStatus(controllerLastState,false);controllerFans(controllerLastState,false);}
}

function controllerFocusTarget(){
  if(!controllerPendingFocus)return;
  const targetId=controllerPendingFocus,generation=++controllerFocusGeneration;controllerPendingFocus=null;
  requestAnimationFrame(()=>requestAnimationFrame(()=>{
    if(generation!==controllerFocusGeneration)return;
    const target=controllerElement(targetId);if(!target||target.closest('.view')?.hidden)return;
    if(!target.matches('input,select,button,a,textarea,[tabindex]'))target.tabIndex=-1;
    target.scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'center'});
    target.focus({preventScroll:true});
  }));
}

function controllerNavigate(route,focusId){
  if(focusId)controllerPendingFocus=focusId;
  const hash=route.startsWith('#')?route:`#${route}`;
  if(location.hash===hash)controllerFocusTarget();else location.hash=hash;
}

document.addEventListener('click',event=>{
  if(event.metaKey||event.ctrlKey||event.shiftKey||event.altKey)return;
  const anchor=event.target.closest('a[data-control-focus]');
  if(anchor){controllerPendingFocus=anchor.dataset.controlFocus;if(location.hash===anchor.getAttribute('href'))controllerFocusTarget();}
  const fileLink=event.target.closest('[data-controller-file]');
  if(fileLink){
    const identity=fileLink.dataset.controllerFile;
    requestAnimationFrame(()=>requestAnimationFrame(()=>{if(typeof selectPrintFile==='function')selectPrintFile(identity);}));
  }
});

controllerElement('quick-light')?.addEventListener('click',()=>{
  if(!controllerBackendAvailable||!controllerLastState?.printer.fresh)return;
  const mode=controllerLastState.printer.telemetry?.hardware?.chamber_light;
  controllerElement(mode==='on'?'light-off':'light-on')?.click();
});
let controllerCameraHome=null;
let controllerCameraPreviousFocus=null;
function controllerSetCameraExpanded(expanded){
  const stage=controllerElement('camera-stage');if(!stage)return;
  if(expanded && !controllerCameraHome){
    controllerCameraHome={parent:stage.parentNode,next:stage.nextSibling};
    controllerCameraPreviousFocus=document.activeElement;
    document.body.append(stage);
    stage.classList.add('camera-expanded');stage.setAttribute('role','dialog');stage.setAttribute('aria-modal','true');stage.setAttribute('aria-label','Expanded printer camera');
    stage.tabIndex=-1;document.body.classList.add('camera-overlay-open');
    controllerElement('camera-exit-fullscreen').hidden=false;
    controllerElement('camera-fullscreen').setAttribute('aria-pressed','true');
    controllerElement('camera-fullscreen').setAttribute('aria-label','Exit fullscreen camera');
    controllerElement('camera-exit-fullscreen').focus();
  }else if(!expanded && controllerCameraHome){
    const origin=controllerCameraHome;controllerCameraHome=null;
    origin.parent.insertBefore(stage,origin.next?.parentNode===origin.parent?origin.next:null);
    stage.classList.remove('camera-expanded');stage.removeAttribute('role');stage.removeAttribute('aria-modal');stage.removeAttribute('aria-label');stage.removeAttribute('tabindex');
    document.body.classList.remove('camera-overlay-open');
    controllerElement('camera-exit-fullscreen').hidden=true;
    controllerElement('camera-fullscreen').setAttribute('aria-pressed','false');
    controllerElement('camera-fullscreen').setAttribute('aria-label','Fullscreen camera');
    if(controllerCameraPreviousFocus?.isConnected)controllerCameraPreviousFocus.focus();
    controllerCameraPreviousFocus=null;
  }
}
controllerElement('camera-fullscreen')?.addEventListener('click',()=>controllerSetCameraExpanded(!controllerCameraHome));
controllerElement('camera-exit-fullscreen')?.addEventListener('click',()=>controllerSetCameraExpanded(false));
document.addEventListener('keydown',event=>{
  if(!controllerCameraHome)return;
  if(event.key==='Escape'){event.preventDefault();controllerSetCameraExpanded(false);return;}
  if(event.key==='Tab'){
    const available=[...controllerElement('camera-stage').querySelectorAll('button:not([disabled]):not([hidden]),a[href]:not([hidden])')].filter(element=>element.getClientRects().length);
    const first=available[0],last=available.at(-1);
    if(event.shiftKey && document.activeElement===first){event.preventDefault();last?.focus();}
    else if(!event.shiftKey && document.activeElement===last){event.preventDefault();first?.focus();}
  }
});
window.addEventListener('hashchange',()=>controllerSetCameraExpanded(false));
controllerElement('camera-snapshot')?.addEventListener('click',()=>{
  if(!controllerBackendAvailable||!controllerLastState?.camera?.fresh||!controllerLastState?.monitor?.running||!controllerLastState?.result||!Number.isFinite(controllerLastState?.monitor?.result_age_seconds)||controllerLastState.monitor.result_age_seconds>10)return;
  const link=document.createElement('a');link.href=`/api/frame.jpg?v=${Date.now()}`;
  link.download=`p1s-camera-${new Date().toISOString().replace(/[:.]/g,'-')}.jpg`;link.click();
});
controllerElement('prepared-queue-refresh')?.addEventListener('click',()=>refreshControllerQueue(true));
window.addEventListener('hashchange',()=>{
  controllerFocusTarget();
  if(typeof activeView!=='undefined'&&activeView==='queue')refreshControllerQueue(true);
});
if(typeof activeView!=='undefined'&&activeView==='queue')refreshControllerQueue(!controllerQueueLoaded);

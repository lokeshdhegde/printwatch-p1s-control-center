'use strict';
// A presentation layer over the existing controls. Every command still passes
// through its original button, validations, confirmation and request handler.
(function(){
  const el=id=>document.getElementById(id),root=el('device-console'),grid=el('dashboard-grid');
  const node=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=String(text);return n;};
  const number=(value,suffix='')=>Number.isFinite(value)?`${Math.round(value*10)/10}${suffix}`:'—';
  const text=(id,value)=>{if(el(id).textContent!==String(value))el(id).textContent=String(value);};
  const homes=new Map([['camera',el('dc-camera-home')],['print',el('dc-print-home')]]),parked=new Map();
  const motionToggle=el('dc-motion-toggle');
  const printMetadata=Array.from(el('dashboard-print-slot').querySelectorAll('.print-meta-chips > span'));
  const liveFrame=el('live-image');
  let lastState=null,unitSignature='',slotSignature='',unitId=null,selectedSlot=null;
  const arrangementKeys={signal:'printwatch.signal.arrangement.v2',glass:'printwatch.glass.arrangement.v1'};
  const currentTheme=()=>document.documentElement.dataset.theme;
  const supportsStudioArrangement=()=>Object.hasOwn(arrangementKeys,currentTheme());
  const arrangementByTheme=new Map();
  for(const [theme,key] of Object.entries(arrangementKeys)){
    let arrangement='studio';
    try{if(localStorage.getItem(key)==='custom')arrangement='custom';}catch{}
    arrangementByTheme.set(theme,arrangement);
  }
  const studioMode=()=>arrangementByTheme.get(currentTheme())==='studio';
  const active=()=>!document.body.classList.contains('dashboard-editing')&&(document.documentElement.dataset.theme==='console'||studioMode());
  // Move the real cards only for the standard layout. A customized dashboard
  // keeps the user's card order, sizes and visibility in the normal grid.
  const lower=node('section','dc-signal-lower');lower.hidden=true;lower.setAttribute('aria-label','Temperature, protection and activity');root.after(lower);
  const signalHomes=new Map(['temp','guard','recent'].map(id=>{const home=node('div','dc-signal-'+id);lower.append(home);return [id,home];}));
  const details=node('details','signal-additional-details');details.id='signal-additional-details';details.hidden=true;
  const summary=node('summary','','More printer details');summary.append(node('span','','Diagnostics, safeguards and print information'));details.append(summary);grid.before(details);
  function presentation(layout){return studioMode()&&!document.body.classList.contains('dashboard-editing')?window.P1SDashboardModel.signal():layout;}
  function setLayoutMode(mode,{reapply=true}={}){
    if(!supportsStudioArrangement())return;
    const theme=currentTheme(),layoutMode=mode==='custom'?'custom':'studio';
    arrangementByTheme.set(theme,layoutMode);
    try{localStorage.setItem(arrangementKeys[theme],layoutMode);}catch{}
    if(reapply)window.P1SDashboard?.reapply();syncLayout();if(lastState)render(lastState);
  }
  function restoreWidgets(){
    for(const [id,record] of parked){const widget=el('dashboard-'+id+'-slot');record.anchor.replaceWith(widget);widget.hidden=record.hidden;}
    parked.clear();
  }
  function syncLayout(){
    const enabled=active(),signal=enabled&&studioMode();root.hidden=!enabled;lower.hidden=!signal;
    document.body.classList.toggle('dc-signal-studio',signal);
    document.body.classList.toggle('dc-signal-custom',supportsStudioArrangement()&&!signal);
    const choice=el('signal-layout-choice');choice.hidden=!supportsStudioArrangement();
    el('dashboard-workspace-mode').value=arrangementByTheme.get(currentTheme())||'studio';
    details.hidden=!signal;
    if(signal){if(grid.parentElement!==details)details.append(grid);}else if(grid.parentElement===details)details.after(grid);
    if(!enabled){restoreWidgets();return;}
    const targets=new Map(homes);if(signal)for(const [id,home] of signalHomes)targets.set(id,home);
    for(const [id,record] of parked){if(targets.has(id))continue;const widget=el('dashboard-'+id+'-slot');record.anchor.replaceWith(widget);widget.hidden=record.hidden;parked.delete(id);}
    for(const [id,home] of targets){
      const widget=el('dashboard-'+id+'-slot');if(widget.parentElement===home)continue;
      const anchor=document.createComment('console '+id+' home');widget.before(anchor);parked.set(id,{anchor,hidden:widget.hidden});widget.hidden=false;home.append(widget);
    }
  }
  function proxy(selector,prepare){
    const source=document.querySelector(selector);if(!source||source.disabled||source.classList.contains('busy'))return;
    if(prepare)prepare();source.click();if(lastState)render(lastState);
  }
  function disabled(id,value){const button=el(id);button.disabled=!!value;}
  function safeSource(selector){const source=document.querySelector(selector);return !source||source.disabled||source.classList.contains('busy');}
  function setOriginal(id,value){el(id).value=String(value);}
  function ready(state){return studioReady(state);}
  const selectSpool=address=>{
    selectedSlot=String(address);
    const spool=studioSlots.find(slot=>String(slot.address)===selectedSlot);
    if(spool)unitId=spool.unit;
    render(lastState);
  };
  const diagram=window.P1SAMSView.mount(el('dc-ams-diagram'),selectSpool);
  function displayedUnit(units){
    const unit=units.find(item=>String(item.id)===String(unitId))||units[0];
    if(unit)unitId=unit.id;
    const key=JSON.stringify(units.map(item=>[item.id,item.name]));
    const select=el('dc-ams-unit');
    if(key!==unitSignature){
      unitSignature=key;
      select.replaceChildren(...units.map(item=>new Option(item.name,item.id)));
    }
    if(unit)select.value=String(unit.id);
    select.hidden=units.length<2;
    return unit;
  }
  function render(state){
    if(!state)return;lastState=state;syncLayout();if(!active())return;
    const p=state.printer,t=p.telemetry||{},ams=t.ams||{},fresh=!!p.fresh,isReady=ready(state),idle=isReady&&studioIdleStates.includes(p.state);
    root.dataset.fresh=String(fresh);root.dataset.printing=String(fresh&&p.state==='RUNNING');
    root.dataset.paused=String(fresh&&p.state==='PAUSE');
    root.dataset.monitoring=String(state.monitor.running);
    root.dataset.chamberSensor=String(!!t.hardware?.chamber_sensor_supported);
    root.dataset.controlsReady=String(isReady);
    for(const chip of printMetadata){
      const value=chip.querySelector('b').textContent.trim();
      chip.classList.toggle('dc-metadata-unavailable',value===''||value==='—');
    }
    motionToggle.hidden=!idle;
    if(!idle)motionToggle.setAttribute('aria-expanded','false');
    const resolution=state.camera?.resolution;
    if(Array.isArray(resolution)&&resolution.length===2&&resolution.every(value=>Number.isFinite(value)&&value>0)){
      root.style.setProperty('--dc-feed-ratio',resolution.join(' / '));
    }else{
      root.style.removeProperty('--dc-feed-ratio');
    }
    root.dataset.liveFrame=String(
      state.monitor.running&&state.camera.fresh&&state.camera.connection_state!=='reconnecting'&&
      typeof state.monitor.result_age_seconds==='number'&&state.monitor.result_age_seconds<10&&!liveFrame.hidden
    );
    text('dc-control-status',!fresh?'Status unavailable':idle?'Motion available':p.state==='RUNNING'?'Printing · motion locked':p.state==='PAUSE'?'Paused · motion locked':'Motion locked');
    text('dc-nozzle',number(p.nozzle_temp));text('dc-nozzle-target','/ '+number(p.nozzle_target)+' °C');text('dc-bed',number(p.bed_temp));text('dc-bed-target','/ '+number(p.bed_target)+' °C');
    text('dc-chamber',number(t.hardware?.chamber_temperature_c,' °C'));text('dc-chamber-note',t.hardware?.chamber_sensor_supported?'Chamber sensor':'P1S · no sensor');
    text('dc-fan-summary',number(t.fans?.part,'%')+' · part');el('dc-fan-icon').classList.toggle('dc-spinning',fresh&&Number.isFinite(t.fans?.part)&&t.fans.part>0);
    text('dc-speed',number(t.speed?.percent,'%'));const light=t.hardware?.chamber_light;text('dc-light-label',light==='on'?'On':light==='off'?'Off':'—');el('dc-light').setAttribute('aria-pressed',String(light==='on'));disabled('dc-light',!fresh||safeSource('#light-on')||safeSource('#light-off'));
    root.querySelectorAll('[data-dc-jog],[data-dc-z]').forEach(button=>button.disabled=!idle);disabled('dc-home',!idle||safeSource('#studio-home'));
    root.querySelectorAll('[data-dc-extrude]').forEach(button=>button.disabled=!idle||(p.nozzle_temp||0)<170||safeSource(`[data-extrude="${button.dataset.dcExtrude}"]`));
    text('dc-motion-note',!isReady?(p.control?.reason||'Connect through local LAN for device controls.'):idle?'Move only with a clear bed. Extrusion requires a hot nozzle.':'Motion controls unlock when the printer is idle.');
    for(const id of ['dc-set-nozzle','dc-set-bed','dc-set-speed','dc-set-fan-part','dc-set-fan-auxiliary','dc-set-fan-chamber'])disabled(id,!isReady);
    const slotList=studioSlots,slotKey=JSON.stringify(slotList.map(s=>[s.address,s.label,s.material]));
    if(slotKey!==slotSignature){
      slotSignature=slotKey;
      const multiUnit=new Set(slotList.map(slot=>slot.unit)).size>1;
      el('dc-slot').replaceChildren(...slotList.map(slot=>{
        const label=(multiUnit?'AMS '+(slot.unit+1)+' / ':'')+'A'+slot.slot+' · '+(slot.material||slot.name);
        const option=new Option(label,slot.address);
        option.title=slot.label;
        return option;
      }));
    }
    if(!slotList.some(s=>String(s.address)===String(selectedSlot))){const slot=slotList.find(s=>s.active)||slotList[0];selectedSlot=slot?String(slot.address):null;}
    if(selectedSlot!==null)el('dc-slot').value=selectedSlot;
    disabled('dc-load',!idle||selectedSlot===null||safeSource('[data-material-action="load"]'));disabled('dc-unload',!idle||safeSource('[data-material-action="unload"]'));
    const unit=displayedUnit(ams.units||[]);
    text('dc-ams-environment',unit?`${unit.name} · ${number(unit.humidity_percent,'%')} RH · ${number(unit.temperature_c,' °C')}`:'No AMS unit reported');
    const flow=window.P1SAMSView.activity(ams,fresh,p.state);
    root.dataset.filamentMotion=flow.motion;
    text('dc-material-flow',flow.label);
    const material=ams.active_filament;
    text('dc-active-material',material?material.slot==='External'?`External spool · ${material.material||'—'}`:
      `${material.unit_name||'AMS'} · Slot ${material.slot} · ${material.material||'—'}`:'No active material reported');
    diagram.render(unit,ams.external_spool,fresh,flow.external,selectedSlot);
    text('dc-monitor-status',state.monitor.running?(state.camera.fresh?'Monitoring live':'Waiting for camera'):'Monitoring standby');el('dc-monitor-dot').dataset.live=String(state.monitor.running&&state.camera.fresh);
    text('dc-arm-status',state.monitor.armed?'Auto-pause armed':'Auto-pause disarmed');el('dc-arm-shortcut').dataset.armed=String(!!state.monitor.armed);
    text('dc-errors-status',state.errors?.active_count?state.errors.active_count+' active fault'+(state.errors.active_count===1?'':'s'):'Diagnostics');
  }
  motionToggle.addEventListener('click',()=>{
    if(motionToggle.hidden)return;
    motionToggle.setAttribute('aria-expanded',String(motionToggle.getAttribute('aria-expanded')!=='true'));
  });
  el('dc-home').addEventListener('click',()=>proxy('#studio-home'));
  document.querySelectorAll('[data-dc-jog]').forEach(button=>button.addEventListener('click',()=>proxy(`[data-jog="${button.dataset.dcJog}"]`,()=>setOriginal('studio-jog-step',el('dc-xy-step').value))));
  document.querySelectorAll('[data-dc-z]').forEach(button=>button.addEventListener('click',()=>{const value=Number(button.dataset.dcZ);proxy(`[data-jog="Z${value>0?'+':'-'}"]`,()=>setOriginal('studio-z-step',Math.abs(value)));}));
  document.querySelectorAll('[data-dc-extrude]').forEach(button=>button.addEventListener('click',()=>proxy(`[data-extrude="${button.dataset.dcExtrude}"]`)));
  for(const action of ['load','unload'])el('dc-'+action).addEventListener('click',()=>proxy(`[data-material-action="${action}"]`,()=>{if(selectedSlot!==null){setOriginal('studio-slot',selectedSlot);el('studio-slot').dispatchEvent(new Event('change',{bubbles:true}));}}));
  el('dc-light').addEventListener('click',()=>proxy(lastState?.printer.telemetry?.hardware?.chamber_light==='on'?'#light-off':'#light-on'));
  el('dc-slot').addEventListener('change',event=>selectSpool(event.target.value));
  el('dc-ams-unit').addEventListener('change',event=>{
    unitId=event.target.value;
    const unit=lastState?.printer.telemetry?.ams?.units?.find(item=>String(item.id)===String(unitId));
    const slot=unit?.slots.find(item=>item.present);
    if(slot)selectedSlot=String(window.P1SAMSView.slotAddress(unit,slot));
    render(lastState);
  });
  el('dc-arm-shortcut').addEventListener('click',()=>{el('dashboard-guard-slot').scrollIntoView({behavior:'smooth',block:'center'});el('arm-button').focus({preventScroll:true});});
  el('dc-change-theme').addEventListener('click',()=>el('pw-appearance').click());el('dc-preview-tab').addEventListener('click',()=>el('open-model-preview').click());
  document.querySelectorAll('[data-dc-dialog]').forEach(button=>button.addEventListener('click',()=>{
    const p=lastState?.printer||{},t=p.telemetry||{};
    if(button.dataset.dcDialog==='dc-temperature-dialog'){el('dc-nozzle-input').value=p.nozzle_target??0;el('dc-bed-input').value=p.bed_target??0;}
    else{el('dc-speed-input').value=String(({Silent:1,Standard:2,Sport:3,Ludicrous:4})[t.speed?.profile]||2);for(const fan of ['part','auxiliary','chamber'])el('dc-fan-'+fan).value=t.fans?.[fan]??0;}
    el(button.dataset.dcDialog).showModal();
  }));
  for(const [button,input,original,selector] of [
    ['dc-set-nozzle','dc-nozzle-input','studio-nozzle','[data-device-action="nozzle"]'],['dc-set-bed','dc-bed-input','studio-bed','[data-device-action="bed"]'],
    ['dc-set-speed','dc-speed-input','studio-speed','[data-device-action="speed"]'],
    ...['part','auxiliary','chamber'].map(fan=>['dc-set-fan-'+fan,'dc-fan-'+fan,'studio-fan-'+fan,`[data-device-action="fan"][data-fan="${fan}"]`])
  ])el(button).addEventListener('click',()=>{if(el(input).value===''||!el(input).reportValidity())return;proxy(selector,()=>setOriginal(original,el(input).value));});
  document.querySelectorAll('[data-dc-close]').forEach(button=>button.addEventListener('click',()=>button.closest('dialog').close()));
  function workflow(){const route=location.hash.slice(1)||'monitor',tab=['controls','ams','images','videos','learning','errors','events','settings','network','developer'].includes(route)?'monitor':route;el('dc-workflow').querySelectorAll('a').forEach(link=>link.classList.toggle('active',link.hash==='#'+tab));}
  window.addEventListener('hashchange',workflow);workflow();
  el('dashboard-workspace-mode').addEventListener('change',event=>setLayoutMode(event.target.value));
  const observer=new MutationObserver(()=>{window.P1SDashboard?.reapply();syncLayout();if(lastState)render(lastState);});observer.observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
  window.P1SConsole={render,syncLayout,restoreWidgets,presentation,setLayoutMode,supportsStudioArrangement,isStudio:studioMode};window.P1SDashboard?.reapply();syncLayout();if(typeof currentState!=='undefined'&&currentState)render(currentState);
})();

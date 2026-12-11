'use strict';

let armingExplanationSignature='';

function renderArmingExplanation(state){
  const mount=document.querySelector('#arming-readiness');
  const button=document.querySelector('#arm-button');
  if(!mount && !button)return;
  const monitor=state.monitor || {},printer=state.printer || {},camera=state.camera || {};
  const rules=state.settings?.detection || {};
  const blockers=[];
  let status='waiting',headline='Auto-pause is not ready';
  if(monitor.armed){
    status='armed';headline='Armed · watching for sustained failure evidence';
    if(button)button.title='Disarm auto-pause';
  }else{
    if(!monitor.running)blockers.push('Start live monitoring.');
    if(!camera.fresh)blockers.push('Wait for a fresh camera frame.');
    if(!Number.isFinite(monitor.result_age_seconds))blockers.push('Wait for the first analyzed camera frame.');
    else if(monitor.result_age_seconds>10)blockers.push('Wait for a fresh analyzed frame; the last analysis is over 10 seconds old.');
    if(!printer.fresh)blockers.push('Connect the printer and wait for fresh status.');
    if(printer.state!=='RUNNING')blockers.push(`The printer must report RUNNING${printer.state?` (currently ${String(printer.state).replaceAll('_',' ').toLowerCase()})`:''}.`);
    if(printer.control?.blocked)blockers.push(printer.control.reason || 'The printer reports that signed commands are required.');
    const later=printer.fresh && printer.layer_fresh && Number.isFinite(printer.layer) && printer.layer>3 && printer.state==='RUNNING';
    if(rules.first_layer_guard && !later){
      blockers.push(printer.fresh && printer.layer_fresh && Number.isFinite(printer.layer) && printer.layer>=0 && printer.layer<=3?'Early-layer guard: wait until layer 4.':'Early-layer guard: wait for a fresh printer layer above 3.');
    }
    if(monitor.policy?.latched)blockers.push('Inspect the print and acknowledge the alert before arming again.');
    if(monitor.action_in_progress)blockers.push('Wait for the current printer action to finish.');
    if(!Array.isArray(rules.pause_classes) || !rules.pause_classes.length)blockers.push('Select at least one auto-pause failure class in Settings.');
    if(!blockers.length){status='ready';headline=rules.auto_arm?'Always auto-arm · arming automatically':'Ready to arm auto-pause';}
    if(button)button.title=blockers.length?blockers.join('\n'):'Camera analysis and the running print are fresh. Arm auto-pause when ready.';
  }
  if(!mount)return;
  const signature=JSON.stringify([status,headline,blockers]);
  if(signature===armingExplanationSignature)return;
  armingExplanationSignature=signature;
  mount.dataset.readiness=status;
  mount.replaceChildren();
  const title=document.createElement('strong');title.textContent=headline;mount.append(title);
  if(blockers.length){
    const list=document.createElement('ul');
    for(const reason of blockers){const item=document.createElement('li');item.textContent=reason;list.append(item);}
    mount.append(list);
  }else{
    const detail=document.createElement('p');
    detail.textContent=status==='armed'?'Automatic pause follows your saved failure classes, confidence and duration rules.':'Arming uses your saved failure classes, confidence and duration rules.';
    mount.append(detail);
  }
}

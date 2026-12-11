'use strict';
const bedEl=id=>document.getElementById(id);
let bedGuardDirty=false,bedGuardState=null,bedGuardFrame=-1,bedGuardReference='';
function bedGuardValues(){return {
  enabled:bedEl('bed-guard-enabled').checked,resume_mode:bedEl('bed-guard-resume-mode').value,
  difference_percent:Number(bedEl('bed-guard-difference').value),clear_frames:Number(bedEl('bed-guard-clear-frames').value),clear_seconds:Number(bedEl('bed-guard-clear-seconds').value),
  roi:['x1','y1','x2','y2'].map(key=>Number(bedEl('bed-guard-'+key).value)/100)
};}
function bedGuardPopulate(config){
  bedEl('bed-guard-enabled').checked=config.enabled;bedEl('bed-guard-resume-mode').value=config.resume_mode;
  bedEl('bed-guard-difference').value=config.difference_percent;bedEl('bed-guard-clear-frames').value=config.clear_frames;bedEl('bed-guard-clear-seconds').value=config.clear_seconds;
  ['x1','y1','x2','y2'].forEach((key,index)=>bedEl('bed-guard-'+key).value=Math.round(config.roi[index]*100));bedGuardRegion();
}
function bedGuardRegion(){
  const values=bedGuardValues().roi,node=bedEl('bed-guard-region');
  node.style.left=values[0]*100+'%';node.style.top=values[1]*100+'%';node.style.width=(values[2]-values[0])*100+'%';node.style.height=(values[3]-values[1])*100+'%';
}
async function bedGuardSave(){
  if(!bedEl('bed-guard-form').reportValidity())throw new Error('Complete the bed-guard settings.');
  const result=await api('/api/bed-guard/settings',{method:'PUT',body:bedGuardValues()});
  if(currentState)currentState.settings.bed_guard=result.settings;
  bedGuardDirty=false;bedEl('bed-guard-save-status').textContent='Saved on this machine.';bedGuardPopulate(result.settings);return result;
}
function bedGuardRender(state){
  bedGuardState=state;const guard=state.bed_guard,config=state.settings.bed_guard;if(!guard||!config)return;
  if(!bedGuardDirty)bedGuardPopulate(config);
  let label='OFF',message='Enable this guard to check for a previous part before the next job.',kind='';
  if(guard.enabled){
    label='READY';message='Idle. One bed check runs when a new print starts.';
    if(guard.holding){label=guard.pause_confirmed?'PAUSED':'CHECK BED';message=guard.pause_confirmed?'The new job was paused once because the bed was not confirmed clear at startup. Remove the previous part before continuing.':'The startup check needs bed clearance. An early pause is requested while the printer is still preparing.';kind='warning';}
    else if(guard.checking){label='CHECKING';message='Checking the bed for this print start.';}
    else if(guard.check_state==='skipped'){label='INACTIVE';message='The early startup check window has ended. Next bed check: the next new print.';}
    else if(guard.check_state==='blocked'){label='CHECK BED';message='Print start was blocked because the bed could not be confirmed empty. Remove the part, confirm clearance or retry the start.';kind='warning';}
    else if(guard.check_state==='passed'){label='CHECKED';message='The start check passed. Bed comparison is inactive for this print.';kind='good';}
    else if(['RUNNING','PAUSE','PREPARE','SLICING'].includes(state.printer.state)){label='INACTIVE';message='Bed comparison is inactive for the current print. Next check: the next new print.';}
    else if(guard.requires_clear){message='Waiting for the next print start. Remove the completed part before sending another job.';}
    if(!state.monitor.running)message+=' Start camera monitoring before the next automatic check, or confirm bed clearance manually.';
    if(!guard.reference_ready)message+=' Capture an empty-bed reference in Settings for visual verification; manual clear confirmation is available.';
    if(guard.holding&&guard.pause_confirmed)message+=guard.resume_mode==='auto'&&!guard.resume_attempted?' Auto-resume checks clear frames only while this guard has the job paused.':' Resume manually after inspecting the bed.';
  }
  if(guard.action_error){kind='warning';message+=' '+guard.action_error;}
  if(guard.warning){kind='warning';message+=' '+guard.warning;}
  setBadge('#bed-guard-badge',label,kind);setBadge('#bed-guard-settings-badge',label,kind);
  bedEl('bed-guard-description').textContent=message;
  const visual=guard.visual||{};
  bedEl('bed-guard-evidence').textContent=guard.enabled&&guard.check_age_seconds!=null?`Last check: ${visual.message||''}${visual.difference_percent!=null?` Changed area ${visual.difference_percent}%.`:''}${guard.checking?` Clear frames ${guard.clear_frames}/${config.clear_frames} · ${guard.clear_seconds}/${config.clear_seconds}s`:''} · ${guard.check_age_seconds}s ago`:'';
  const canClear=state.printer.fresh&&['IDLE','FINISH','FAILED','PAUSE'].includes(state.printer.state);
  bedEl('bed-guard-confirm-dashboard').hidden=!guard.enabled||!guard.requires_clear;
  disableUnlessBusy('#bed-guard-confirm-dashboard',!canClear||guard.action_in_progress);
  bedEl('bed-guard-resume').hidden=!guard.enabled||!guard.holding;
  disableUnlessBusy('#bed-guard-resume',!state.printer.fresh||state.printer.state!=='PAUSE'||guard.action_in_progress);
  disableUnlessBusy('#bed-guard-capture',!canClear||state.printer.state==='PAUSE'||!state.monitor.running||!state.camera.fresh);
  disableUnlessBusy('#bed-guard-clear',!canClear||guard.action_in_progress);
  if(location.hash==='#settings'){
    if(state.camera.fresh&&state.monitor.frame_count>0){
      if(bedGuardFrame===-1){bedEl('bed-guard-live').src='/api/frame.jpg?v='+Date.now();bedGuardFrame=state.monitor.frame_count;}
      bedEl('bed-guard-live').hidden=false;bedEl('bed-guard-region').hidden=false;bedEl('bed-guard-live-note').hidden=true;
    }else{bedEl('bed-guard-live').hidden=true;bedEl('bed-guard-region').hidden=true;bedEl('bed-guard-live-note').hidden=false;bedGuardFrame=-1;}
    const version=guard.reference_ready?String(guard.reference_at):'';
    if(version&&version!==bedGuardReference){bedEl('bed-guard-reference').src='/api/bed-guard/reference.png?v='+encodeURIComponent(version);bedGuardReference=version;}
    if(!version)bedGuardReference='';
    bedEl('bed-guard-reference').hidden=!version;bedEl('bed-guard-reference-note').hidden=!!version;
  }
}
bedEl('bed-guard-form').addEventListener('input',()=>{bedGuardDirty=true;bedGuardRegion();bedEl('bed-guard-save-status').textContent='Unsaved changes';});
bedEl('bed-guard-form').addEventListener('submit',event=>{event.preventDefault();withBusy(bedEl('bed-guard-save'),bedGuardSave);});
['bed-guard-enabled','bed-guard-resume-mode'].forEach(id=>bedEl(id).addEventListener('change',()=>withBusy(bedEl('bed-guard-save'),bedGuardSave)));
bedEl('bed-guard-capture').addEventListener('click',()=>withBusy(bedEl('bed-guard-capture'),async()=>{
  if(!bedEl('bed-guard-empty-confirm').checked)throw new Error('Inspect and confirm the bed is completely empty before capturing its reference.');
  await bedGuardSave();await api('/api/bed-guard/reference',{method:'POST',body:{confirm:'BED IS EMPTY'}});
  bedEl('bed-guard-empty-confirm').checked=false;bedGuardReference='';toast('Empty-bed reference saved locally.');
}));
bedEl('bed-guard-clear').addEventListener('click',()=>withBusy(bedEl('bed-guard-clear'),async()=>{
  if(!bedEl('bed-guard-empty-confirm').checked)throw new Error('Confirm you inspected the bed and removed the previous part.');
  await api('/api/bed-guard/clear',{method:'POST',body:{confirm:'BED IS EMPTY'}});bedEl('bed-guard-empty-confirm').checked=false;toast('Bed confirmed clear. No print command was sent.');
}));
bedEl('bed-guard-confirm-dashboard').addEventListener('click',()=>withBusy(bedEl('bed-guard-confirm-dashboard'),async()=>{
  if(!await confirmation('Confirm the bed is clear?','Inspect the full build plate and remove the previous part, purge waste and any tools. This records your manual confirmation; it does not resume the printer.','Bed is clear'))return;
  await api('/api/bed-guard/clear',{method:'POST',body:{confirm:'BED IS EMPTY'}});toast('Bed confirmed clear.');
}));
bedEl('bed-guard-resume').addEventListener('click',()=>printerAction('resume',bedEl('bed-guard-resume')));
bedEl('bed-guard-config-link').addEventListener('click',()=>requestAnimationFrame(()=>bedEl('bed-guard-settings').scrollIntoView({behavior:'smooth',block:'start'})));
bedEl('bed-guard-refresh-view').addEventListener('click',()=>{bedGuardFrame=-1;if(bedGuardState)bedGuardRender(bedGuardState);});
window.addEventListener('hashchange',()=>{if(location.hash==='#settings')bedGuardFrame=-1;if(bedGuardState)bedGuardRender(bedGuardState);});
window.P1SBedGuard={render:bedGuardRender};
if(typeof currentState!=='undefined'&&currentState)bedGuardRender(currentState);

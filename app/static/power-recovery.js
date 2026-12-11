'use strict';
const recoveryEl=id=>document.getElementById(id);
let recoveryDirty=false;
async function savePowerRecovery(){
  if(!recoveryEl('power-recovery-form').reportValidity())throw new Error('Complete the recovery settings.');
  const result=await api('/api/power-recovery/settings',{method:'PUT',body:{
    enabled:recoveryEl('power-recovery-enabled').checked,
    stable_seconds:Number(recoveryEl('power-recovery-seconds').value),
    stable_reports:Number(recoveryEl('power-recovery-reports').value),
    retry_seconds:Number(recoveryEl('power-recovery-retry-seconds').value),
    max_attempts:Number(recoveryEl('power-recovery-max-attempts').value)
  }});
  recoveryDirty=false;
  if(currentState){currentState.settings.power_recovery=result.settings;currentState.power_recovery=result.status;renderPowerRecovery(currentState);}
  recoveryEl('power-recovery-save-status').textContent='Saved on this machine.';
}
function renderPowerRecovery(state){
  const recovery=state.power_recovery,config=state.settings.power_recovery;if(!recovery||!config)return;
  if(!recoveryDirty){
    recoveryEl('power-recovery-enabled').checked=config.enabled;
    recoveryEl('power-recovery-seconds').value=config.stable_seconds;
    recoveryEl('power-recovery-reports').value=config.stable_reports;
    recoveryEl('power-recovery-retry-seconds').value=config.retry_seconds??180;
    recoveryEl('power-recovery-max-attempts').value=config.max_attempts??3;
  }
  const labels={off:'OFF',waiting:'WAITING',watching:'WATCHING',offline:'OFFLINE',restoring:'RESTORING',unconfirmed:'WAITING FOR REPORT',blocked:'WAITING',stabilizing:'VERIFYING',resuming:'RECOVERING',retry_wait:'RETRY WAIT',refreshing:'REFRESHING',exhausted:'LIMIT REACHED',reheating:'REHEATING',verifying:'VERIFYING PRINT',resumed:'RESUMED',running:'RUNNING',attention:'CHECK PRINTER',attempted:'ATTEMPTED',cancelled:'CANCELLED',expired:'EXPIRED',finished:'ENDED',changed:'JOB CHANGED'};
  const kind=['attention','blocked','unconfirmed','expired','exhausted'].includes(recovery.phase)?'warning':['resumed','running','watching'].includes(recovery.phase)?'good':'';
  ['power-recovery-badge','power-recovery-settings-badge'].forEach(id=>setBadge('#'+id,labels[recovery.phase]||'WAITING',kind));
  ['power-recovery-description','power-recovery-status'].forEach(id=>recoveryEl(id).textContent=recovery.message);
  const parts=[];
  if(recovery.filename)parts.push(`${recovery.filename} · saved ${recovery.saved_progress}% · layer ${recovery.saved_layer}`);
  if(recovery.pending&&recovery.current_progress!=null)parts.push(`Restored ${recovery.current_progress}% · layer ${recovery.current_layer??'—'} / ${recovery.current_total_layers??'—'}`);
  const attempts=recovery.attempt_count??(recovery.attempted?1:0),limit=recovery.max_attempts??config.max_attempts??3;
  const retry=[];
  if(recovery.pending||attempts>0)retry.push(`${attempts} / ${limit} Resume attempts used`);
  if(recovery.pending&&Number.isFinite(recovery.next_retry_at)&&recovery.next_retry_at>0){
    const seconds=Math.max(0,Math.ceil(recovery.next_retry_at-Date.now()/1000));
    const countdown=seconds>=60?`${Math.floor(seconds/60)}m ${seconds%60}s`:`${seconds}s`;
    retry.push(seconds>0?`Next retry check in ${countdown}`:'Retry check due · waiting for fresh printer status');
  }
  if(recovery.phase==='refreshing')retry.push('Refreshing printer status before considering another Resume');
  if(recovery.phase==='exhausted')retry.push('Attempt limit reached · inspect the printer and resume manually');
  const retryText=retry.join(' · ');
  if(retryText)parts.push(retryText);
  recoveryEl('power-recovery-retry-status').textContent=retryText||`If still paused, check again after ${config.retry_seconds??180} seconds. Up to ${limit} total attempts.`;
  if(recovery.pending&&recovery.temperatures){
    const t=recovery.temperatures,saved=recovery.saved_heater_targets;
    parts.push(`Nozzle ${t.nozzle_temp??'—'} / ${t.nozzle_target??'—'} °C · bed ${t.bed_temp??'—'} / ${t.bed_target??'—'} °C${t.fresh?'':' · waiting for fresh temperatures'}`);
    if(saved)parts.push(`Saved targets: nozzle ${saved.nozzle} °C · bed ${saved.bed} °C`);
  }
  if(recovery.blockers?.length>1)parts.push('Also waiting: '+recovery.blockers.slice(1).join(' '));
  if(recovery.phase==='stabilizing')parts.push(`${recovery.stable_reports}/${config.stable_reports} reports · ${Math.floor(recovery.stable_seconds)}/${config.stable_seconds}s verified`);
  recoveryEl('power-recovery-evidence').textContent=parts.join(' · ');
  ['power-recovery-cancel','power-recovery-cancel-settings'].forEach(id=>{
    recoveryEl(id).hidden=!recovery.pending;
    disableUnlessBusy('#'+id,recovery.action_in_progress);
  });
}
recoveryEl('power-recovery-form').addEventListener('input',()=>{recoveryDirty=true;recoveryEl('power-recovery-save-status').textContent='Unsaved changes';});
recoveryEl('power-recovery-form').addEventListener('submit',event=>{event.preventDefault();withBusy(recoveryEl('power-recovery-save'),savePowerRecovery);});
recoveryEl('power-recovery-enabled').addEventListener('change',()=>withBusy(recoveryEl('power-recovery-save'),savePowerRecovery));
['power-recovery-cancel','power-recovery-cancel-settings'].forEach(id=>recoveryEl(id).addEventListener('click',()=>withBusy(recoveryEl(id),async()=>{
  await api('/api/power-recovery/cancel',{method:'POST'});toast('Automatic recovery cancelled. No printer command was sent.');await refresh();
})));
recoveryEl('power-recovery-config-link').addEventListener('click',()=>requestAnimationFrame(()=>recoveryEl('power-recovery-settings').scrollIntoView({behavior:'smooth',block:'start'})));
window.P1SPowerRecovery={render:renderPowerRecovery};
if(typeof currentState!=='undefined'&&currentState)renderPowerRecovery(currentState);

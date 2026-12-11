'use strict';
let studioDefaultsLoaded=false, studioSlotsSignature='', studioSlots=[];
const studioDirty=new Set(),studioPendingPreferences=new Map();
let printLibrary=[],selectedPrintId=null,printLibraryBusy=false,printMappingSignature='';
const studioIdleStates=['IDLE','FINISH','FAILED'];
function studioReady(state=currentState){return !!state && state.printer.fresh && state.settings.printer.connection_mode==='lan' && state.printer.control?.manual_allowed===true;}
function studioIdle(){return studioReady() && studioIdleStates.includes(currentState.printer.state);}
function studioSet(id,value){const input=$('#'+id);if(input && value!=null && document.activeElement!==input && !studioDirty.has(id))input.value=String(value);}
function selectedStudioSlot(){return studioSlots.find(slot=>String(slot.address)===$('#studio-slot').value);}
const studioPreferenceFields={'studio-rfid-start':'startup_read','studio-rfid-insert':'insert_read','studio-remaining':'remaining'};
function renderStudioPreferences(state){
  const preferences=state.printer.telemetry?.ams?.preferences || {},meta=state.printer.report_meta || {};
  for(const [id,pending] of studioPendingPreferences){
    if(state.printer.fresh&&meta.session===pending.session&&meta.revision>pending.revision&&preferences[pending.key]===pending.value){studioDirty.delete(id);studioPendingPreferences.delete(id);}
  }
  for(const [id,key] of Object.entries(studioPreferenceFields)){
    const input=$('#'+id),reported=preferences[key];
    if(studioDirty.has(id))continue;
    input.indeterminate=typeof reported!=='boolean';
    if(typeof reported==='boolean')input.checked=reported;
  }
  const unknown=Object.keys(studioPreferenceFields).filter(id=>$('#'+id).indeterminate);
  $('#studio-ams-pref-status').textContent=unknown.length?'Some preferences are not reported by this firmware. Choose each “unknown” option explicitly before applying.':Object.keys(studioPreferenceFields).some(id=>studioPendingPreferences.has(id))?'Request delivered; waiting for the printer to report the selected preferences.':Object.keys(studioPreferenceFields).some(id=>studioDirty.has(id))?'Edited preferences are ready to apply. These reading options apply to all connected AMS units.':'Preferences follow the printer’s reported settings. These reading options apply to all connected AMS units.';
  const idle=studioReady(state)&&studioIdleStates.includes(state.printer.state)&&(state.printer.telemetry?.ams?.units||[]).some(unit=>unit.id<4);
  disableUnlessBusy('#studio-ams-save',!idle || unknown.length>0);
  const refill=$('#studio-auto-refill'),reported=preferences.auto_refill;
  if(!studioDirty.has(refill.id)){refill.indeterminate=typeof reported!=='boolean';if(typeof reported==='boolean')refill.checked=reported;}
  disableUnlessBusy('#studio-auto-refill-save',!idle || refill.indeterminate);
  $('#studio-auto-refill-status').textContent=refill.indeterminate?'Auto-refill is not reported. Choose on or off explicitly before applying.':studioPendingPreferences.has(refill.id)?'Request delivered; waiting for the printer to confirm Auto-refill.':studioDirty.has(refill.id)?'Edited Auto-refill choice is ready to apply.':'Firmware switches to a matching available spool when the current one runs out.';
}
function studioSlotValues(slot){return {'studio-material':slot.material || 'PLA','studio-filament-color':slot.color || '#ffffff','studio-preset':slot.preset || 'GFL99','studio-min-temp':slot.nozzle_min_c || 190,'studio-max-temp':slot.nozzle_max_c || 230,'studio-load-temp':slot.nozzle_min_c&&slot.nozzle_max_c?Math.round((slot.nozzle_min_c+slot.nozzle_max_c)/2):220};}
function loadStudioSlot(){const slot=selectedStudioSlot();if(!slot)return;for(const [id,value] of Object.entries(studioSlotValues(slot))){studioDirty.delete(id);$('#'+id).value=String(value);}}
function renderStudio(state){
  const ready=studioReady(state),idle=ready && studioIdleStates.includes(state.printer.state),data=state.printer.telemetry || {},p=state.printer;
  $('#studio-job-state').textContent=`${telemetryLabel(p.state)}${Number.isFinite(p.progress)?` · ${p.progress}%`:''}`;disableUnlessBusy('#studio-pause',!ready || p.state!=='RUNNING');disableUnlessBusy('#studio-resume',!ready || p.state!=='PAUSE');disableUnlessBusy('#studio-cancel',!ready || !['RUNNING','PAUSE','PREPARE','SLICING'].includes(p.state));
  const reason=ready ? 'Local printer controls are available. Each action is sent only when you press its button.' : state.settings.printer.connection_mode!=='lan' ? 'Select Local LAN in Settings for these controls.' : (p.control?.blocked ? 'Enable LAN Only + Developer Mode on the printer for controls and SD transfers. You can import files locally now.' : 'Connect your printer in LAN Only + Developer Mode and wait for fresh status.');
  setBadge('#studio-control-badge',ready?'LAN CONTROL READY':'CONTROLS UNAVAILABLE',ready?'good':'warning');
  $('#studio-control-note').textContent=reason;$('#files-control-note').textContent=ready?'Import locally, send to the SD card, then explicitly start the selected plate.':reason;
  $('#studio-nozzle-now').textContent=telemetryNumber(p.nozzle_temp,' °C');$('#studio-bed-now').textContent=telemetryNumber(p.bed_temp,' °C');
  studioSet('studio-nozzle',p.nozzle_target);studioSet('studio-bed',p.bed_target);
  const level={Silent:1,Standard:2,Sport:3,Ludicrous:4}[data.speed?.profile];studioSet('studio-speed',level);
  for(const fan of ['part','auxiliary','chamber'])studioSet('studio-fan-'+fan,data.fans?.[fan]);
  studioSet('studio-recording',data.camera?.ipcam_record==='enable');studioSet('studio-timelapse',data.camera?.timelapse==='enable');
  studioSet('studio-nozzle-size',data.hardware?.nozzle_diameter_mm);studioSet('studio-nozzle-type',data.hardware?.nozzle_type);
  const slots=(data.ams?.units || []).filter(unit=>unit.id<4).flatMap(unit=>unit.slots.filter(slot=>slot.present).map(slot=>({...slot,unit:unit.id,address:unit.id*4+slot.slot-1,label:`${unit.name} · Slot ${slot.slot} · ${slot.name}`})));
  studioSlots=slots;
  const signature=JSON.stringify(slots.map(({address,label})=>({address,label})));
  if(signature!==studioSlotsSignature){studioSlotsSignature=signature;const previous=$('#studio-slot').value;$('#studio-slot').replaceChildren(...slots.map(slot=>new Option(slot.label,String(slot.address))));if(slots.some(slot=>String(slot.address)===previous))$('#studio-slot').value=previous;if($('#studio-slot').value!==previous)loadStudioSlot();}
  const selected=selectedStudioSlot();if(selected)for(const [id,value] of Object.entries(studioSlotValues(selected)))studioSet(id,value);
  $$('[data-device-action]').forEach(button=>{const action=button.dataset.deviceAction;disableUnlessBusy('#'+(button.id || (button.id='control-'+action+'-'+(button.dataset.fan || 'main'))),!ready || (action==='home' && !idle));});
  $$('[data-jog]').forEach(button=>button.disabled=!idle || button.classList.contains('busy'));
  $$('[data-extrude]').forEach(button=>button.disabled=!idle || (p.nozzle_temp || 0)<170 || button.classList.contains('busy'));
  $$('[data-material-action]').forEach(button=>button.disabled=!idle || (button.dataset.materialAction!=='unload' && !slots.length) || button.classList.contains('busy'));
  $$('[data-camera-action]').forEach(button=>button.disabled=!ready || button.classList.contains('busy'));
  ['#studio-filament-save','#studio-ams-save','#studio-nozzle-save'].forEach(selector=>disableUnlessBusy(selector,!idle));
  disableUnlessBusy('#studio-filament-save',!idle || !slots.length);
  renderStudioPreferences(state);
  const ams=data.ams || {},hasFilament=ams.extruder_has_filament;
  const rfidBusy=ams.state==='Reading RFID'||ams.motion==='loading'||ams.motion==='unloading'||(ams.units||[]).some(unit=>(unit.slots||[]).some(slot=>slot.rfid_reading===true));
  const rfidReason=!idle?'Re-read is available when the printer is idle.':hasFilament===true?'Unload filament from the toolhead before re-reading an AMS spool.':hasFilament!==false?'Waiting for the toolhead filament sensor report.':rfidBusy?'AMS is busy. Wait for its current operation to finish.':!slots.length?'Insert a spool into the AMS first.':'Re-read uses the normal Bambu RFID operation. Any spool rotation is managed by the printer.';
  const rfidSource=$('[data-material-action="rfid"]');rfidSource.disabled=rfidSource.classList.contains('busy')||!idle||!slots.length||hasFilament!==false||rfidBusy;
  $('#studio-rfid-note').textContent=rfidReason;
  if($('#dc-rfid')){$('#dc-rfid').disabled=rfidSource.disabled;$('#dc-rfid').title=rfidReason;}
  ['#studio-light-on','#studio-light-off'].forEach(selector=>disableUnlessBusy(selector,!p.fresh));
  disableUnlessBusy('#refresh-sd-files',!ready);
  if(!studioDefaultsLoaded){const d=state.settings.print_defaults || {};$('#print-bed-type').value=d.bed_type || 'auto';$('#print-bed-leveling').checked=d.bed_leveling ?? true;$('#print-vibration').checked=!!d.vibration_cali;$('#print-timelapse').checked=!!d.timelapse;$('#print-use-ams').checked=d.use_ams ?? true;studioDefaultsLoaded=true;}
  renderPrintAvailability();
  window.P1SPrintWorkspace?.stateUpdated();
}
$$('.studio-grid input,.studio-grid select').forEach(input=>input.addEventListener('input',()=>studioDirty.add(input.id)));
Object.keys(studioPreferenceFields).forEach(id=>$('#'+id).addEventListener('change',event=>{event.target.indeterminate=false;studioPendingPreferences.delete(id);studioDirty.add(id);if(currentState)renderStudioPreferences(currentState);}));
$('#studio-slot').addEventListener('change',loadStudioSlot);
$('#studio-auto-refill').addEventListener('change',event=>{event.target.indeterminate=false;studioPendingPreferences.delete(event.target.id);studioDirty.add(event.target.id);if(currentState)renderStudioPreferences(currentState);});
$('#studio-auto-refill-save').addEventListener('click',()=>{if($('#studio-auto-refill').indeterminate)return;studioAction($('#studio-auto-refill-save'),{action:'ams_auto_refill',enabled:$('#studio-auto-refill').checked});});
[['studio-pause','pause'],['studio-resume','resume'],['studio-cancel','stop']].forEach(([id,action])=>$('#'+id).addEventListener('click',()=>printerAction(action,$('#'+id))));
async function studioAction(button,payload){await withBusy(button,async()=>{if(button.dataset.valueInput){const input=$('#'+button.dataset.valueInput);if(input.value==='' || !input.reportValidity())throw new Error('Enter a valid value before applying this setting.');}const meta={...currentState?.printer?.report_meta};const result=await api('/api/printer/control',{method:'POST',body:payload});
const preferenceChanges=payload.action==='ams_options'?Object.entries(studioPreferenceFields):payload.action==='ams_auto_refill'?[['studio-auto-refill','auto_refill']]:[];
for(const [id,key] of preferenceChanges){const value=key==='auto_refill'?payload.enabled:payload[key];if(result.confirmed){studioDirty.delete(id);studioPendingPreferences.delete(id);}else if(result.delivered)studioPendingPreferences.set(id,{key,value,session:meta.session,revision:meta.revision});}
if(button.dataset.valueInput)studioDirty.delete(button.dataset.valueInput);toast(result.message);await refreshEvents();});}
$$('[data-device-action]').forEach(button=>button.addEventListener('click',()=>studioAction(button,{action:button.dataset.deviceAction,fan:button.dataset.fan || 'part',value:button.dataset.valueInput?Number($('#'+button.dataset.valueInput).value):0})));
$$('[data-jog]').forEach(button=>button.addEventListener('click',()=>{const axis=button.dataset.jog[0],sign=button.dataset.jog[1]==='+'?1:-1;studioAction(button,{action:'jog',axis,value:sign*Number($(axis==='Z'?'#studio-z-step':'#studio-jog-step').value)});}));
$$('[data-extrude]').forEach(button=>button.addEventListener('click',()=>studioAction(button,{action:'extrude',value:Number(button.dataset.extrude)})));
$$('[data-material-action]').forEach(button=>button.addEventListener('click',()=>{const slot=selectedStudioSlot(),action=button.dataset.materialAction;if(action!=='unload'&&!slot)return;if(action!=='rfid'&&!$('#studio-load-temp').reportValidity())return;studioAction(button,{action,unit:slot?.unit ?? 0,slot:slot?.slot ?? 1,...(action==='rfid'?{}:{temperature:Number($('#studio-load-temp').value)})});}));
$$('[data-camera-action]').forEach(button=>button.addEventListener('click',()=>studioAction(button,{action:button.dataset.cameraAction,enabled:$('#'+button.dataset.valueInput).value==='true'})));
$('#studio-filament-save').addEventListener('click',()=>{const slot=selectedStudioSlot();studioAction($('#studio-filament-save'),{action:'filament',unit:slot?.unit || 0,slot:slot?.slot || 1,material:$('#studio-material').value.trim(),color:$('#studio-filament-color').value.slice(1)+'FF',preset:$('#studio-preset').value.trim(),nozzle_min:Number($('#studio-min-temp').value),nozzle_max:Number($('#studio-max-temp').value)});});
$('#studio-ams-save').addEventListener('click',()=>{if(Object.keys(studioPreferenceFields).some(id=>$('#'+id).indeterminate))return;studioAction($('#studio-ams-save'),{action:'ams_options',unit:selectedStudioSlot()?.unit ?? 0,startup_read:$('#studio-rfid-start').checked,insert_read:$('#studio-rfid-insert').checked,remaining:$('#studio-remaining').checked});});
$('#studio-nozzle-save').addEventListener('click',()=>studioAction($('#studio-nozzle-save'),{action:'nozzle_hardware',value:Number($('#studio-nozzle-size').value),nozzle_type:$('#studio-nozzle-type').value}));
$('#studio-light-on').addEventListener('click',()=>printerAction('light_on',$('#studio-light-on')));$('#studio-light-off').addEventListener('click',()=>printerAction('light_off',$('#studio-light-off')));
// Open the existing form, preserving one set of controls and their handlers.
(function(){
  const dialog=$('#studio-filament-dialog'),home=$('#studio-filament-dialog-home'),body=$('#controls-ams .panel-body');
  let anchor=null,opener=null;
  function pickDashboardSlot(){const value=$('#dc-slot')?.value;if(value!==undefined&&studioSlots.some(slot=>String(slot.address)===value)){if($('#studio-slot').value!==value){$('#studio-slot').value=value;loadStudioSlot();}return true;}return false;}
  $$('[data-open-filament-settings]').forEach(button=>button.addEventListener('click',()=>{
    if(dialog.open)return;opener=button;if(button.id==='dc-filament-settings')pickDashboardSlot();
    anchor=document.createComment('filament settings home');body.before(anchor);home.append(body);dialog.showModal();
  }));
  $('#studio-filament-close').addEventListener('click',()=>dialog.close());
  dialog.addEventListener('close',()=>{if(anchor){anchor.replaceWith(body);anchor=null;}opener?.focus({preventScroll:true});});
  window.addEventListener('hashchange',()=>{if(dialog.open)dialog.close();});
  $('#dc-rfid')?.addEventListener('click',()=>{if(!pickDashboardSlot())return;const source=$('[data-material-action="rfid"]');if(source&&!source.disabled&&!source.classList.contains('busy'))source.click();});
})();
function selectedPrintFile(){return printLibrary.find(file=>file.id===selectedPrintId);}
function printOptions(){return {bed_type:$('#print-bed-type').value,bed_leveling:$('#print-bed-leveling').checked,vibration_cali:$('#print-vibration').checked,timelapse:$('#print-timelapse').checked,use_ams:$('#print-use-ams').checked};}
function renderPrintAvailability(){const file=selectedPrintFile(),ready=studioReady();const staged=file?.staged && file.staged.serial===currentState?.settings.printer.serial && file.staged.host===currentState?.settings.printer.host;disableUnlessBusy('#send-print-file',!file || file.needs_slicing || !ready);disableUnlessBusy('#start-print-file',!file || file.needs_slicing || !staged || !studioIdle() || !file.plates.some(plate=>String(plate.number)===$('#print-plate').value));}
function renderPrintPlate(){
  const file=selectedPrintFile();if(!file || file.needs_slicing)return;
  const plate=file.plates.find(plate=>plate.number===Number($('#print-plate').value));
  if(!plate){$('#print-plate-details').textContent='Choose a sliced plate to continue.';$('#print-ams-mapping').replaceChildren();printMappingSignature='';return;}
  $('#print-plate-details').textContent=[file.kind==='gcode'?'Plain G-code uses its own embedded print setup':plate.name,Number.isFinite(plate.weight_g)?`${plate.weight_g} g estimated`:null,Number.isFinite(plate.estimated_seconds)?`${Math.round(plate.estimated_seconds/60)} min`:null].filter(Boolean).join(' · ');
  const use=$('#print-use-ams').checked && file.kind==='3mf';
  const ids=plate.materials?.map(material=>Number(material.id)).filter(Number.isInteger) || [];
  const zeroBased=ids.includes(0);const count=Math.min(16,zeroBased?Math.max(...ids)+1:Math.max(1,...ids));
  const signature=JSON.stringify([file.id,plate.number,use,studioSlots.map(slot=>[slot.address,slot.label])]);
  if(signature===printMappingSignature)return;
  printMappingSignature=signature;
  const previous=[...document.querySelectorAll('[data-print-map]')].map(select=>select.value);
  $('#print-ams-mapping').innerHTML=use?`<div class="mapping-title">Filament mapping</div>${Array.from({length:count},(_,i)=>{const material=plate.materials?.find(material=>Number(material.id)===i+(zeroBased?0:1));return `<label class="field">${escapeHTML(material?.type || `Filament ${i+1}`)}${Number.isFinite(material?.used_g)?` · ${material.used_g} g`:''}<select data-print-map="${i}">${studioSlots.map(slot=>`<option value="${slot.address}">${escapeHTML(slot.label)}</option>`).join('')}</select></label>`;}).join('')}`:'';
  $$('[data-print-map]').forEach((select,index)=>{if([...select.options].some(option=>option.value===previous[index]))select.value=previous[index];});
}
function clearPrintSelection(message='Select a file from your library.'){
  selectedPrintId=null;
  $('#print-start-form').hidden=true;$('#model-slicing-panel').hidden=true;
  $('#print-file-summary').className='telemetry-empty';$('#print-file-summary').textContent=message;
  setBadge('#print-file-status','SELECT A FILE','');
  window.P1SPreview?.selectionChanged(null);renderPrintAvailability();
}
function selectPrintFile(identity,{review=false,plate=null}={}){
  selectedPrintId=identity;
  const file=selectedPrintFile();if(!file)return;
  const model=!!file.needs_slicing;
  $$('[data-print-file]').forEach(button=>button.closest('.print-file-row').classList.toggle('selected',button.dataset.printFile===identity));
  $('#print-start-form').hidden=model;
  $('#model-slicing-panel').hidden=!model;
  ['#print-use-ams','#print-bed-type','#print-bed-leveling','#print-vibration','#print-timelapse'].forEach(selector=>$(selector).disabled=file.kind==='gcode');
  $('#print-file-summary').className='print-file-summary';
  $('#print-file-summary').innerHTML=`<strong>${escapeHTML(file.filename)}</strong><span>${(file.size/1024/1024).toFixed(2)} MB · ${model?'Model · needs slicing':`${file.plates.length} sliced plate${file.plates.length===1?'':'s'}`}</span><small>${escapeHTML(model?'Open in Bambu Studio, slice, then export the sliced plate back to this workspace.':[file.printer_model,file.nozzle_diameter?`${file.nozzle_diameter} mm nozzle`:null].filter(Boolean).join(' · ') || 'Review the sliced printer profile before starting.')}</small>`;
  $('#print-plate').replaceChildren(...file.plates.map(plate=>new Option(plate.name,String(plate.number))));
  if(review && !model){
    if(plate!==null && file.plates.some(item=>item.number===plate))$('#print-plate').value=String(plate);
    else if(plate!==null || file.plates.length>1){const choice=new Option('Choose a sliced plate','',true,true);choice.disabled=true;$('#print-plate').prepend(choice);$('#print-plate').value='';}
  }
  if(file.kind==='gcode')$('#print-use-ams').checked=false;
  setBadge('#print-file-status',model?'NEEDS SLICING':file.staged?'SENT TO PRINTER':'LOCAL FILE',file.staged?'good':'');
  printMappingSignature='';renderPrintPlate();renderPrintAvailability();
  if(typeof renderSlicingHandoff==='function')renderSlicingHandoff();
  window.P1SPreview?.selectionChanged(file);
}
async function refreshPrintFiles(force=false){if(printLibraryBusy){await printLibraryBusy;if(force)return refreshPrintFiles();return;}const request=(async()=>{try{const snapshot=await api('/api/print-files');printLibrary=snapshot.files;window.P1SPreview?.libraryChanged(printLibrary);$('#print-file-list').innerHTML=printLibrary.length?printLibrary.map(file=>`<div class="print-file-row ${file.id===selectedPrintId?'selected':''}"><button class="file-pick" data-print-file="${file.id}"><svg><use href="#i-printer"/></svg><span><strong>${escapeHTML(file.filename)}</strong><small>${(file.size/1024/1024).toFixed(2)} MB · ${file.needs_slicing?'Model · needs slicing':`${file.plates.length} plate${file.plates.length===1?'':'s'}`}${file.staged?' · SD copy sent':''}</small></span></button><button class="icon-button" data-remove-file="${file.id}" aria-label="Remove ${escapeHTML(file.filename)} from local library"><svg><use href="#i-close"/></svg></button></div>`).join(''):'<div class="telemetry-empty">No print files yet.<br>Import a model or sliced project to get started.</div>';$$('[data-print-file]').forEach(button=>button.addEventListener('click',()=>selectPrintFile(button.dataset.printFile)));$$('[data-remove-file]').forEach(button=>button.addEventListener('click',()=>withBusy(button,async()=>{if(!await confirmation('Remove local file?','This removes the imported copy from this Mac. Any SD-card copy stays on the printer.','Remove local copy'))return;await api(`/api/print-files/${button.dataset.removeFile}`,{method:'DELETE'});if(selectedPrintId===button.dataset.removeFile){selectedPrintId=null;$('#print-start-form').hidden=true;$('#model-slicing-panel').hidden=true;$('#print-file-summary').textContent='Select a file from your library.';}await refreshPrintFiles(true);})));const transfer=snapshot.transfer;$('#print-transfer-status').hidden=!transfer;if(transfer)$('#print-transfer-status').textContent=['uploading','downloading'].includes(transfer.status)?`${transfer.status==='downloading'?'Importing from SD':'Sending to printer'} · ${transfer.total?Math.min(100,Math.round(transfer.sent/transfer.total*100)):0}%`:transfer.status==='completed'?'SD transfer complete. Select the plate and press Start when ready.':transfer.error || 'Transfer stopped.';if(selectedPrintId && selectedPrintFile()){setBadge('#print-file-status',selectedPrintFile().needs_slicing?'NEEDS SLICING':selectedPrintFile().staged?'SENT TO PRINTER':'LOCAL FILE',selectedPrintFile().staged?'good':'');renderPrintPlate();renderPrintAvailability();}window.P1SPrintWorkspace?.libraryUpdated(snapshot);}catch(error){if(activeView==='files')toast(error.message,true);}})();printLibraryBusy=request;try{await request;}finally{if(printLibraryBusy===request)printLibraryBusy=false;}}
$('#print-file-input').addEventListener('change',async event=>{
  const file=event.target.files[0];if(!file)return;
  if(file.size>512*1024*1024){toast('Choose a file under 512 MB.',true);event.target.value='';return;}
  const form=new FormData();form.append('file',file);
  try{
    event.target.disabled=true;toast('Importing and inspecting file…');
    const record=await api('/api/print-files/import',{method:'POST',form});
    await refreshPrintFiles(true);selectPrintFile(record.id);
    if(record.needs_slicing){await openModelInStudio(record.id);}
    else toast('Sliced file imported locally. Ready to prepare.');
  }catch(error){toast(error.message,true);}finally{event.target.value='';event.target.disabled=false;}
});
$('#send-print-file').addEventListener('click',()=>withBusy($('#send-print-file'),async()=>{await api(`/api/print-files/${selectedPrintId}/send`,{method:'POST'});toast('Transfer started. Printing will not start automatically.');await refreshPrintFiles(true);}));
$('#print-start-form').addEventListener('submit',event=>{
  event.preventDefault();
  withBusy($('#start-print-file'),async()=>{
    const file=selectedPrintFile(),plate=file?.plates.find(item=>String(item.number)===$('#print-plate').value);
    if(!file||!plate)return;
    const body={...printOptions(),plate:plate.number,ams_mapping:$$('[data-print-map]').map(select=>Number(select.value)),confirm:'START PRINT'};
    if(!await confirmation('Start selected plate?',file.filename+'\n'+plate.name+'\n\nThe printer will heat and move. Check the build plate is clear and the correct filament is selected. Auto-pause remains disarmed.','Start print'))return;
    if(selectedPrintId!==file.id||$('#print-plate').value!==String(plate.number))throw new Error('The selected file or plate changed. Review the current selection before starting.');
    const result=await api(`/api/print-files/${file.id}/start`,{method:'POST',body});
    toast(result.message);await refreshEvents();
  });
});
$('#print-plate').addEventListener('change',()=>{renderPrintPlate();renderPrintAvailability();});$('#print-use-ams').addEventListener('change',renderPrintPlate);
$('#save-print-defaults').addEventListener('click',()=>withBusy($('#save-print-defaults'),async()=>{await api('/api/settings',{method:'PUT',body:{print_defaults:printOptions()}});toast('Default print options saved.');}));
$('#export-workspace-settings').addEventListener('click',()=>{const blob=new Blob([JSON.stringify(currentState.settings,null,2)],{type:'application/json'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='printwatch-settings.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});
$('#import-workspace-settings').addEventListener('change',async event=>{const file=event.target.files[0];if(!file)return;try{if(file.size>1024*1024)throw new Error('Choose a settings JSON file under 1 MB.');const values=JSON.parse(await file.text());const saved=await api('/api/settings',{method:'PUT',body:values});populateSettings(saved);studioDefaultsLoaded=false;await refresh();toast('Settings imported and saved.');}catch(error){toast(error.message,true);}finally{event.target.value='';}});
window.addEventListener('hashchange',()=>{if(activeView==='files')refreshPrintFiles();});
setInterval(()=>{if(activeView==='files')refreshPrintFiles();},2500);
if(currentState)renderStudio(currentState);if(activeView==='files')refreshPrintFiles();

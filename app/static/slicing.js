'use strict';
const presetCategories=['printer','process','filament'];
let importedPresets={presets:[],selection:{}},cloudPresetCatalog=[],slicerWorkspace={installed:false,jobs:[]};
let slicerWorkspaceBusy=false,presetLoadPromise=null,presetChoicesDirty=false,slicerFirstLoad=true;
const announcedSlicedResults=new Set();

function renderSlicingPresets(){
  for(const category of presetCategories){
    const select=$('#slicer-preset-'+category),previous=select.value;
    select.replaceChildren(new Option('Use the profile in Studio',''));
    const local=importedPresets.presets.filter(p=>p.category===category);
    if(local.length){
      const group=document.createElement('optgroup');group.label='Imported on this Mac';
      local.forEach(p=>group.append(new Option(p.name,'local:'+p.id)));select.append(group);
    }
    for(const scope of ['user','system']){
      if(scope==='system' && !$('#show-system-presets').checked)continue;
      const entries=cloudPresetCatalog.filter(p=>p.category===category && p.scope===scope && !local.some(l=>l.setting_id===p.setting_id));
      if(!entries.length)continue;
      const group=document.createElement('optgroup');group.label=scope==='user'?'Your Cloud presets':'Built-in Cloud profiles';
      entries.sort((a,b)=>a.name.localeCompare(b.name)).forEach(p=>group.append(new Option(p.name,'cloud:'+p.setting_id)));select.append(group);
    }
    const wanted=presetChoicesDirty?previous:importedPresets.selection[category]?'local:'+importedPresets.selection[category]:'';
    if([...select.options].some(option=>option.value===wanted))select.value=wanted;
  }
  $('#download-studio-presets').hidden=!Object.values(importedPresets.selection).some(Boolean);
}

async function loadLocalSlicingPresets(){
  if(!presetLoadPromise)presetLoadPromise=api('/api/presets').then(result=>{importedPresets=result;renderSlicingPresets();}).catch(error=>{presetLoadPromise=null;throw error;});
  return presetLoadPromise;
}

async function saveSlicingPresets(quiet=false){
  await loadLocalSlicingPresets();
  const choices=Object.fromEntries(presetCategories.map(category=>[category,$('#slicer-preset-'+category).value]));
  const selection={};
  for(const category of presetCategories){
    const value=choices[category];
    if(value.startsWith('cloud:')){
      if(!quiet)$('#cloud-presets-note').textContent=`Importing ${category==='process'?'print process':category} preset…`;
      const result=await api('/api/cloud/presets/import',{method:'POST',body:{setting_id:value.slice(6)}});
      selection[category]=result.imported.id;importedPresets=result;
    }else selection[category]=value.startsWith('local:')?value.slice(6):null;
  }
  importedPresets=await api('/api/presets/selection',{method:'PUT',body:selection});
  presetChoicesDirty=false;renderSlicingPresets();
  const count=Object.values(selection).filter(Boolean).length;
  $('#cloud-presets-note').textContent=count?`${count} selected preset${count===1?'':'s'} saved locally. Their config bundle is included when you open a model in Studio.`:'Studio will use its current profiles.';
  if(!quiet)toast('Preset choices saved. Imported settings stay available after restarting.');
  if($('#imported-preset-details').open)await renderImportedPresetSettings();
}

async function renderImportedPresetSettings(){
  const container=$('#preset-settings-content');container.replaceChildren();
  const ids=presetCategories.map(category=>importedPresets.selection[category]).filter(Boolean);
  if(!ids.length){container.textContent='Import and select a preset to inspect its settings.';return;}
  for(const identity of ids){
    const result=await api('/api/presets/'+identity);
    const section=document.createElement('details'),summary=document.createElement('summary'),pre=document.createElement('pre');
    summary.textContent=`${result.preset.name} · ${result.preset.setting_count} settings`;
    pre.textContent=JSON.stringify(result.settings,null,2);
    section.append(summary,pre);container.append(section);
  }
}

async function refreshSlicerWorkspace(){
  if(slicerWorkspaceBusy)return;
  slicerWorkspaceBusy=true;
  try{
    slicerWorkspace=await api('/api/slicer');
    let incoming=false;
    for(const job of slicerWorkspace.jobs){
      for(const identity of job.imports){
        if(!announcedSlicedResults.has(identity)){
          if(!slicerFirstLoad){incoming=true;toast('Sliced export imported. Select Prepare sliced result to continue.');}
          announcedSlicedResults.add(identity);
        }
      }
    }
    slicerFirstLoad=false;
    if(incoming)await refreshPrintFiles(true);
    renderSlicingHandoff();
  }catch(error){if(activeView==='files')toast(error.message,true);}
  finally{slicerWorkspaceBusy=false;}
}

function renderSlicingHandoff(){
  const file=selectedPrintFile();if(!file?.needs_slicing)return;
  const job=slicerWorkspace.jobs.find(job=>job.source_id===file.id);
  $('#download-source-model').href=`/api/print-files/${file.id}/download`;
  $('#open-model-studio').textContent=job?'Reopen in Bambu Studio':'Open in Bambu Studio';
  $('#open-studio-folder').hidden=!job;
  $('#stop-studio-watch').hidden=!job?.watching;
  $('#studio-export-path').hidden=!job;
  $('#studio-handoff-status').hidden=false;
  if(!job){
    $('#studio-handoff-status').textContent=slicerWorkspace.installed?'Ready to open in Bambu Studio. A dedicated export folder will be created for this model.':'Install Bambu Studio in Applications, then open this model. You can import sliced results from another slicer too.';
    $('#studio-imported-results').replaceChildren();return;
  }
  $('#studio-output-directory').value=job.output_directory;
  const results=job.imports.map(identity=>printLibrary.find(record=>record.id===identity)).filter(Boolean);
  $('#studio-handoff-status').textContent=job.error || (!job.watching?'Folder watching stopped. Your model, presets and exports remain saved.':results.length?'Sliced result imported. New complete exports in this folder will also be imported.':'Waiting for your sliced export. In Studio, export the sliced plate as .gcode.3mf to the folder below.');
  $('#studio-handoff-status').classList.toggle('warning',!!job.error);
  $('#studio-imported-results').innerHTML=results.slice().reverse().map(record=>`<button class="sliced-result-card" data-prepare-sliced="${record.id}"><svg><use href="#i-printer"/></svg><span><strong>Prepare sliced result</strong><small>${escapeHTML(record.filename)} · ${record.plates.length} plate${record.plates.length===1?'':'s'}</small></span><svg><use href="#i-arrow"/></svg></button>`).join('');
  $$('[data-prepare-sliced]').forEach(button=>button.addEventListener('click',()=>selectPrintFile(button.dataset.prepareSliced)));
}

async function openModelInStudio(identity){
  await loadLocalSlicingPresets();
  if(presetChoicesDirty)await saveSlicingPresets(true);
  const job=await api(`/api/slicer/${identity}/open`,{method:'POST'});
  slicerWorkspace.jobs=[job,...slicerWorkspace.jobs.filter(existing=>existing.id!==job.id)];
  slicerWorkspace.installed=true;renderSlicingHandoff();
  toast('Opened Bambu Studio. Export the sliced plate into the displayed folder to import it automatically.');
}

$('#refresh-cloud-presets').addEventListener('click',()=>withBusy($('#refresh-cloud-presets'),async()=>{
  await loadLocalSlicingPresets();
  $('#cloud-presets-note').textContent='Reading your synced Cloud presets…';
  try{
    const result=await api('/api/cloud/presets?refresh=true');cloudPresetCatalog=result.presets;renderSlicingPresets();
    const count=cloudPresetCatalog.filter(p=>p.scope==='user').length;
    $('#cloud-presets-note').textContent=count?`${count} user preset${count===1?'':'s'} found. Choose from the dropdowns, then import your selections.`:'No synced user presets were returned. Save and sync your presets in Bambu Studio using the same account, then refresh. Built-in profiles are available with the checkbox below.';
  }catch(error){$('#cloud-presets-note').textContent=error.message;throw error;}
}));
$('#import-cloud-presets').addEventListener('click',()=>withBusy($('#import-cloud-presets'),()=>saveSlicingPresets()));
presetCategories.forEach(category=>$('#slicer-preset-'+category).addEventListener('change',()=>{presetChoicesDirty=true;$('#cloud-presets-note').textContent='Preset selection changed. Press Import selected presets to save, or open a model to use these choices.';}));
$('#show-system-presets').addEventListener('change',renderSlicingPresets);
$('#imported-preset-details').addEventListener('toggle',()=>{if($('#imported-preset-details').open)renderImportedPresetSettings().catch(error=>toast(error.message,true));});
$('#open-model-studio').addEventListener('click',()=>withBusy($('#open-model-studio'),()=>openModelInStudio(selectedPrintId)));
$('#open-studio-folder').addEventListener('click',()=>withBusy($('#open-studio-folder'),async()=>{const result=await api(`/api/slicer/${selectedPrintId}/folder`,{method:'POST'});toast(result.message);}));
$('#copy-studio-folder').addEventListener('click',async()=>{
  try{await navigator.clipboard.writeText($('#studio-output-directory').value);toast('Export folder path copied.');}
  catch(error){$('#studio-output-directory').select();toast('Select and copy the export folder path.');}
});
$('#stop-studio-watch').addEventListener('click',()=>withBusy($('#stop-studio-watch'),async()=>{const result=await api(`/api/slicer/${selectedPrintId}/stop`,{method:'POST'});toast(result.message);await refreshSlicerWorkspace();}));
$('#sliced-result-input').addEventListener('change',async event=>{
  const file=event.target.files[0],source=selectedPrintId;if(!file || !source)return;
  let imported=null;
  try{
    event.target.disabled=true;
    if(file.size>512*1024*1024)throw new Error('Choose a sliced result under 512 MB.');
    const form=new FormData();form.append('file',file);
    imported=await api('/api/print-files/import',{method:'POST',form});
    if(imported.needs_slicing){await api('/api/print-files/'+imported.id,{method:'DELETE'});throw new Error('This result is not sliced. Export the sliced plate as .gcode.3mf in Studio.');}
    await api(`/api/slicer/${source}/result`,{method:'POST',body:{result_id:imported.id}});
    announcedSlicedResults.add(imported.id);
    await refreshPrintFiles(true);await refreshSlicerWorkspace();selectPrintFile(imported.id);
    toast('Sliced result imported and linked to your model.');
  }catch(error){toast(error.message,true);}finally{event.target.disabled=false;event.target.value='';}
});
function loadSlicingWorkspace(){loadLocalSlicingPresets().catch(error=>toast(error.message,true));refreshSlicerWorkspace();}
window.addEventListener('hashchange',()=>{if(activeView==='files')loadSlicingWorkspace();});
setInterval(()=>{if(activeView==='files')refreshSlicerWorkspace();},3000);
if(activeView==='files')loadSlicingWorkspace();

'use strict';

let geminiLoaded=false,geminiLoading=null,geminiBusy=false,geminiHistory=[],geminiSettings=null;
let geminiWidgetOpen=false;
const geminiEl=id=>document.getElementById(id);
// Reparent the same conversation so drafts, requests and controls stay shared.
const geminiConversation=document.querySelector('.gemini-conversation');
function geminiWidgetUnread(value){
  geminiEl('gemini-chat-unread').hidden=!value;
  geminiEl('gemini-chat-launcher').setAttribute('aria-label',geminiWidgetOpen?'Minimize Gemini chat':value?'Open Gemini chat, new reply':'Open Gemini chat');
}
function geminiSetWidget(open,restoreFocus=true){
  geminiWidgetOpen=open;
  const widget=geminiEl('gemini-widget'),launcher=geminiEl('gemini-chat-launcher');
  if(open){
    geminiEl('gemini-widget-body').append(geminiConversation);
    geminiEl('gemini-chat-placeholder').hidden=false;
    widget.hidden=false;
    geminiLoad().catch(error=>geminiError(error.message));
    geminiEl('gemini-message').focus({preventScroll:true});
  }else{
    geminiEl('gemini-chat-home').append(geminiConversation);
    geminiEl('gemini-chat-placeholder').hidden=true;
    widget.hidden=true;
    if(restoreFocus)launcher.focus({preventScroll:true});
  }
  launcher.setAttribute('aria-expanded',String(open));
  geminiEl('gemini-launcher-icon').setAttribute('href',open?'#i-close':'#i-chat');
  launcher.title=open?'Minimize chat':'Chat with your printer';
  geminiWidgetUnread(false);
}
function geminiFullChat(settings=false){
  geminiSetWidget(false,false);
  if(location.hash!=='#chat')location.hash='chat';
  requestAnimationFrame(()=>geminiEl(settings?'gemini-api-key':'gemini-message').focus({preventScroll:false}));
}
function geminiError(message=''){geminiEl('gemini-error').textContent=message;geminiEl('gemini-error').hidden=!message;}
function geminiContextStatus(){
  if(!geminiSettings?.has_api_key)return 'Add your Gemini key to get started';
  const printer=typeof currentState==='undefined'?null:currentState?.printer;
  return `${printer?.fresh?'Live printer report':'Printer offline / stale'} · ${geminiSettings.allow_controls?'controls enabled':'reports only'}`;
}
function geminiBusyState(value){
  geminiBusy=value;
  ['gemini-send','gemini-clear','gemini-save-settings','gemini-load-models','gemini-forget-key'].forEach(id=>geminiEl(id).disabled=value);
  geminiEl('gemini-send').textContent=value?'Working…':'Send';
  geminiEl('gemini-messages').setAttribute('aria-busy',String(value));
  geminiEl('gemini-chat-launcher').classList.toggle('is-working',value);
  geminiEl('gemini-widget-status').textContent=value?'Reading context and handling your request…':geminiContextStatus();
}
function geminiApplySettings(settings){
  geminiSettings=settings;
  geminiEl('gemini-model').value=settings.model;
  geminiEl('gemini-allow-controls').checked=settings.allow_controls;
  geminiEl('gemini-api-key').value='';
  geminiEl('gemini-api-key').placeholder=settings.has_api_key?'Saved · leave blank to keep':'Paste API key';
  geminiEl('gemini-key-status').textContent=settings.has_api_key?`Key saved encrypted · ${settings.credential_storage}`:'Your key is encrypted on this machine.';
  geminiEl('gemini-connection').textContent=settings.has_api_key?(settings.allow_controls?'REPORTS + CONTROLS':'REPORTS ONLY'):'SET UP GEMINI';
  geminiEl('gemini-settings-status').textContent=settings.warning||'';
  if(!geminiBusy)geminiEl('gemini-widget-status').textContent=geminiContextStatus();
}
function geminiRenderMessages(){
  const mount=geminiEl('gemini-messages');mount.replaceChildren();
  if(!geminiHistory.length){
    const welcome=document.createElement('div');welcome.className='gemini-welcome';
    const title=document.createElement('h2');title.textContent='A conversation with your printer.';
    const text=document.createElement('p');text.textContent='Save your Gemini key, then ask about your current print, AMS or recent warnings. Request controls in plain language.';
    welcome.append(title,text);mount.append(welcome);
  }
  for(const message of geminiHistory){
    const row=document.createElement('article');row.className='gemini-message '+message.role;
    const label=document.createElement('div');label.className='gemini-message-label';label.textContent=message.role==='user'?'You':'Gemini';
    const body=document.createElement('div');body.className='gemini-message-text';body.textContent=message.text;
    row.append(label,body);
    if(message.role==='assistant'&&message.execution){
      const evidence=document.createElement('small');evidence.className='gemini-evidence';
      const sources={get_printer_report:'printer report',get_error_incidents:'error details',get_recent_events:'recent logs',get_print_files:'file library',get_system_guide:'app guide'};
      const context=message.context||{};
      const used=[context.app_guide?'app guide':null,context.observed_at?(context.printer_fresh?'live report':'stale / offline report'):null,...(message.sources||[]).map(name=>sources[name])].filter(Boolean);
      evidence.textContent=(message.execution==='answer_only'?'Answer only · no controls used':'Recorded action results')+(used.length?' · Context: '+[...new Set(used)].join(', '):'');
      if(context.observed_at)evidence.title='Report captured '+new Date(context.observed_at).toLocaleString();
      row.append(evidence);
    }
    if(message.frame_attached){const note=document.createElement('small');note.textContent='Camera frame attached';row.append(note);}
    for(const action of message.actions||[]){
      const card=document.createElement('div');card.className='gemini-action-card';
      card.dataset.status=action.status;
      const names={printer_command:'Printer control',device_control:'Device control',monitor_control:'Monitoring',connection_control:'Printer connection',set_auto_arm:'Always auto-arm',configure_lighting:'Automatic chamber light',configure_power_recovery:'Power recovery',configure_bed_guard:'Bed-clear guard',update_detection_settings:'Detection settings',set_learning_capture:'Learning capture',send_print_file:'Send file to printer',start_print_file:'Start print'};
      const statuses={attempted:'Attempted · check printer',completed:'App action completed',confirmed:'Printer confirmed',delivered:'Sent · not yet confirmed',confirmation_required:'Waiting for your confirmation',unconfirmed:'Not confirmed',failed:'Failed · see reason',blocked:'Not performed',expired:'Confirmation expired'};
      const title=document.createElement('strong');title.textContent=names[action.tool]||action.tool.replaceAll('_',' ');
      const status=document.createElement('small');status.className='gemini-action-status';status.textContent=statuses[action.status]||action.status;
      const args=document.createElement('pre');args.textContent=JSON.stringify(action.arguments,null,2);
      const detail=document.createElement('p');detail.textContent=action.message||action.result?.message||action.result?.error||action.status;
      const request=document.createElement('details'),summary=document.createElement('summary');summary.textContent='Requested values';request.append(summary,args);
      card.append(title,status,detail,request);
      if(action.status==='confirmation_required'&&action.result?.confirmation_required){
        const description=document.createElement('p');description.textContent=action.result.description;
        const button=document.createElement('button');button.type='button';button.className='button small';button.textContent=action.result.label||'Confirm action';
        button.addEventListener('click',()=>geminiConfirm(action.result.confirmation_id,button));card.append(description,button);
      }
      row.append(card);
    }
    mount.append(row);
  }
  mount.scrollTop=mount.scrollHeight;
}
async function geminiCompleteDashboardActions(message){
  for(const action of message.actions||[]){
    if(action.status==='failed'||action.result?.dashboard_camera!=='start_browser')continue;
    try{
      await refresh();
      if(!currentState?.monitor.running||currentState.settings.camera.kind!=='browser')continue;
      await openWebcam();
      startWebcamFrames();
      action.result.message='Browser camera opened and frame uploads started. Watch the dashboard for fresh analysis.';
    }catch(error){
      stopWebcam();
      // Match the dashboard start-button cleanup if camera permission fails.
      if(currentState?.monitor.running&&currentState.settings.camera.kind==='browser')await api('/api/monitor/stop',{method:'POST'}).catch(()=>{});
      action.status='failed';action.message=error.message;
      geminiError(error.message+' Monitoring has been stopped.');
    }
  }
}
async function geminiLoad(force=false){
  if(geminiLoading)return geminiLoading;
  if(geminiLoaded&&!force)return;
  geminiLoading=(async()=>{const result=await api('/api/gemini/chat');geminiHistory=result.messages;geminiApplySettings(result.settings);geminiRenderMessages();geminiLoaded=true;})().finally(()=>geminiLoading=null);
  return geminiLoading;
}
async function geminiSaveSettings(forget=false){
  const result=await api('/api/gemini/settings',{method:'PUT',body:{api_key:geminiEl('gemini-api-key').value.trim(),model:geminiEl('gemini-model').value.trim(),allow_controls:geminiEl('gemini-allow-controls').checked,forget_key:forget}});
  geminiApplySettings(result);geminiEl('gemini-settings-status').textContent=forget?'Key removed.':'Saved. Your settings stay on this machine.';
}
geminiEl('gemini-settings-form').addEventListener('submit',async event=>{
  event.preventDefault();if(geminiBusy)return;geminiBusyState(true);geminiError();
  try{await geminiSaveSettings();}catch(error){geminiError(error.message);}finally{geminiBusyState(false);}
});
geminiEl('gemini-forget-key').addEventListener('click',async()=>{
  if(geminiBusy)return;geminiBusyState(true);geminiError();
  try{await geminiSaveSettings(true);}catch(error){geminiError(error.message);}finally{geminiBusyState(false);}
});
geminiEl('gemini-load-models').addEventListener('click',async()=>{
  if(geminiBusy)return;geminiBusyState(true);geminiError();
  try{
    if(geminiEl('gemini-api-key').value.trim())await geminiSaveSettings();
    const result=await api('/api/gemini/models');
    geminiEl('gemini-model-options').replaceChildren(...result.models.map(model=>new Option(model.name,model.id)));
    geminiEl('gemini-settings-status').textContent=`Loaded ${result.models.length} models. Choose one and save. Free quota depends on your Google project.`;
  }catch(error){geminiError(error.message);}finally{geminiBusyState(false);}
});
geminiEl('gemini-chat-form').addEventListener('submit',async event=>{
  event.preventDefault();if(geminiBusy)return;
  const input=geminiEl('gemini-message'),message=input.value.trim();if(!message)return;
  if(!geminiSettings?.has_api_key){geminiError('Save your Gemini API key in Chat settings first.');geminiFullChat(true);return;}
  geminiBusyState(true);geminiError();
  const before=[...geminiHistory];
  geminiHistory.push({role:'user',text:message,frame_attached:geminiEl('gemini-attach-frame').checked});geminiRenderMessages();input.value='';
  try{
    const result=await api('/api/gemini/chat',{method:'POST',body:{message,include_frame:geminiEl('gemini-attach-frame').checked,request_id:crypto.randomUUID()}});
    await geminiCompleteDashboardActions(result.message);
    geminiHistory=[...before,result.user,result.message].slice(-24);geminiRenderMessages();
    if(!geminiWidgetOpen&&location.hash!=='#chat')geminiWidgetUnread(true);
    await refresh();await refreshEvents();
  }catch(error){geminiHistory=before;geminiRenderMessages();input.value=message;geminiError(error.message);}
  finally{geminiBusyState(false);if(geminiConversation.contains(document.activeElement))input.focus({preventScroll:true});}
});
geminiEl('gemini-message').addEventListener('keydown',event=>{if(event.key==='Enter'&&!event.shiftKey&&!event.isComposing){event.preventDefault();if(!geminiBusy)geminiEl('gemini-chat-form').requestSubmit();}});
geminiEl('gemini-clear').addEventListener('click',async()=>{
  if(geminiBusy)return;geminiBusyState(true);geminiError();
  try{const result=await api('/api/gemini/chat',{method:'DELETE'});geminiHistory=result.messages;geminiRenderMessages();}
  catch(error){geminiError(error.message);}finally{geminiBusyState(false);}
});
document.querySelectorAll('[data-gemini-prompt]').forEach(button=>button.addEventListener('click',()=>{geminiEl('gemini-message').value=button.dataset.geminiPrompt;geminiEl('gemini-message').focus();}));
async function geminiConfirm(confirmationId,button){
  if(geminiBusy)return;geminiBusyState(true);button.disabled=true;geminiError();
  try{
    const response=await api('/api/gemini/confirm',{method:'POST',body:{confirmation_id:confirmationId}});
    await geminiLoad(true);await refresh();await refreshEvents();
    if(response.result.error)geminiError(response.result.error);
  }catch(error){geminiError(error.message);}
  finally{geminiBusyState(false);}
}
function geminiRenderContext(state){
  if(!geminiBusy)geminiEl('gemini-widget-status').textContent=geminiContextStatus();
  if(!geminiEl('gemini-live-context'))return;
  const printer=state.printer;
  geminiEl('gemini-live-context').textContent=`${printer.fresh?'Live':'Stale / offline'} · ${printer.state}\n${printer.filename}\nLayer ${printer.layer??'—'} / ${printer.total_layers??'—'} · ${printer.progress??'—'}%\nAuto-pause ${state.monitor.armed?'armed':'disarmed'} · camera ${state.camera.fresh?'live':'not fresh'}`;
}
function geminiOnRoute(){
  if(location.hash==='#chat'){
    if(geminiWidgetOpen)geminiSetWidget(false,false);
    geminiWidgetUnread(false);
    geminiLoad().catch(error=>geminiError(error.message));
  }
}
geminiEl('gemini-chat-launcher').addEventListener('click',()=>geminiSetWidget(!geminiWidgetOpen));
geminiEl('gemini-widget-close').addEventListener('click',()=>geminiSetWidget(false));
geminiEl('gemini-widget-expand').addEventListener('click',()=>geminiFullChat());
geminiEl('gemini-widget-settings').addEventListener('click',()=>geminiFullChat(true));
geminiEl('gemini-return-full').addEventListener('click',()=>geminiFullChat());
document.addEventListener('keydown',event=>{
  if(event.key==='Escape'&&geminiWidgetOpen&&!document.querySelector('dialog[open]')){event.preventDefault();geminiSetWidget(false);}
});
window.addEventListener('hashchange',geminiOnRoute);
window.P1SGemini={render:geminiRenderContext};
if(typeof currentState!=='undefined'&&currentState)geminiRenderContext(currentState);
geminiOnRoute();

'use strict';

const errorEl=id=>document.getElementById(id);
let errorData=null,errorRequest=null,errorInitialized=false,errorSummary=null,errorRenderKey='';
let errorSeen;
try{errorSeen=new Set(JSON.parse(localStorage.getItem('printwatch-errors-seen')||'[]'));}catch{errorSeen=new Set();}
const errorPopups=new Map();
const errorNode=(tag,className,text)=>{const node=document.createElement(tag);if(className)node.className=className;if(text!==undefined)node.textContent=String(text);return node;};
const errorTime=value=>value?new Date(value*1000).toLocaleString():'';
function errorGuide(url,label){
  if(!url)return null;
  try{const parsed=new URL(url);if(parsed.protocol!=='https:'||!['e.bambulab.com','wiki.bambulab.com'].includes(parsed.hostname))return null;}
  catch{return null;}
  const link=errorNode('a','text-link',label);link.href=url;link.target='_blank';link.rel='noopener noreferrer';return link;
}
function errorEmpty(message){return errorNode('div','errors-empty',message);}
function errorBadge(label,severity){return errorNode('span','error-severity '+severity,label);}
function errorStatus(row){return row.active?(row.source==='printer'&&!errorData?.printer_fresh?'Last reported':'Active'):row.recorded_event?'Recorded':row.other_printer?'Other printer':'Resolved';}
function errorAskGemini(row){
  if(typeof geminiSetWidget==='function')geminiSetWidget(true);else location.hash='chat';
  const input=document.getElementById('gemini-message');
  if(input){input.value=`Help me troubleshoot ${row.code||row.title}: ${row.message}. Explain the steps from the system guide and current reports. Do not send printer commands unless I ask.`;input.focus();}
}
async function errorAcknowledge(id){
  await api(`/api/errors/${encodeURIComponent(id)}/acknowledge`,{method:'POST'});
  errorPopups.get(id)?.remove();errorPopups.delete(id);await errorsRefresh();
}
function errorCard(row,lookup=false){
  const card=errorNode('article','error-card '+row.severity);
  const heading=errorNode('div','error-card-heading');
  heading.append(errorBadge(row.severity==='fatal'?'Critical':row.severity,row.severity));
  if(!lookup)heading.append(errorNode('span','error-lifecycle',errorStatus(row)));
  heading.append(errorNode('span','error-category',row.category||row.source));card.append(heading);
  if(row.code)card.append(errorNode('code','error-code',row.code));
  card.append(errorNode('h3','',row.title),errorNode('p','error-message',row.message));
  if(!row.known)card.append(errorNode('p','field-help','Meaning not found in this catalog version. Use the official lookup rather than guessing.'));
  if(!lookup){
    const times=errorNode('div','error-timestamps');
    times.append(errorNode('span','',`First seen ${errorTime(row.first_seen)}`));
    if(row.active)times.append(errorNode('span','',`Last seen ${errorTime(row.last_seen)}`));
    if(row.resolved_at&&!row.recorded_event)times.append(errorNode('span','',`Cleared ${errorTime(row.resolved_at)}`));
    if(row.acknowledged_at)times.append(errorNode('span','',`Acknowledged ${errorTime(row.acknowledged_at)}`));
    card.append(times);
  }
  const actions=errorNode('div','error-card-actions');
  const guide=errorGuide(row.guide_url,row.known?'Open Bambu guide ↗':'Bambu code lookup ↗');if(guide)actions.append(guide);
  const wiki=errorGuide(row.wiki_url,'Wiki article ↗');if(wiki)actions.append(wiki);
  if(row.code){
    const copy=errorNode('button','text-link','Copy code');copy.type='button';
    copy.addEventListener('click',async()=>{try{await navigator.clipboard.writeText(row.code);toast('Error code copied.');}catch{toast('Select and copy the displayed code.',true);}});actions.append(copy);
  }
  const ask=errorNode('button','text-link','Ask Gemini');ask.type='button';ask.addEventListener('click',()=>errorAskGemini(row));actions.append(ask);
  if(!lookup&&!row.acknowledged_at){
    const ack=errorNode('button','button small','Acknowledge');ack.type='button';ack.addEventListener('click',()=>withBusy(ack,()=>errorAcknowledge(row.id)));actions.append(ack);
  }
  card.append(actions);return card;
}
function errorRenderList(){
  if(!errorData)return;
  const mode=errorEl('errors-filter-state').value,severity=errorEl('errors-filter-severity').value,source=errorEl('errors-filter-source').value;
  const query=errorEl('errors-filter-query').value.trim().toLowerCase();
  const rows=errorData.incidents.filter(row=>(mode==='all'||mode==='active'&&row.active||mode==='history'&&!row.active||mode==='unread'&&!row.acknowledged_at&&row.severity!=='info') &&
    (severity==='all'||row.severity===severity)&&(source==='all'||row.source===source)&&(!query||[row.code,row.title,row.message,row.category].join(' ').toLowerCase().includes(query)));
  const signature=JSON.stringify([mode,severity,source,query,errorData.printer_fresh,rows]);if(signature===errorRenderKey)return;errorRenderKey=signature;
  const mount=errorEl('errors-incidents-list');
  mount.replaceChildren(...rows.map(row=>errorCard(row)));
  if(!rows.length)mount.append(errorEmpty(mode==='active'?(errorData.printer_fresh?'No active faults in the latest report.':'No active incidents recorded. Printer status is not fresh; a clear printer state cannot be confirmed.'):'No incidents match these filters.'));
}
function errorRenderSummary(summary){
  errorSummary=summary;
  errorEl('errors-active-count').textContent=summary.active_count;
  errorEl('errors-unread-count').textContent=summary.unacknowledged_count;
  errorEl('errors-freshness').textContent=summary.printer_fresh?'Fresh printer report':'Printer status stale / offline';
  const count=summary.unacknowledged_count;
  for(const id of ['nav-errors-count','controller-notifications-count']){const node=errorEl(id);node.textContent=count>99?'99+':count;node.hidden=!count;}
  const active=(summary.active||[]).filter(row=>row.severity!=='info');
  const banner=errorEl('errors-active-banner');banner.hidden=!summary.active_count;
  errorEl('errors-active-banner-text').textContent=`${summary.active_count} ${summary.printer_fresh?'active':'active / last-reported'} fault${summary.active_count===1?'':'s'}${active[0]?` · ${active[0].code||active[0].title}`:''}`;
}
function errorPreferenceSync(){
  errorEl('errors-popups').checked=localStorage.getItem('printwatch-error-popups')!=='false';
  errorEl('errors-sound').checked=localStorage.getItem('printwatch-sound')!=='false';
}
function errorNotify(rows){
  if(!rows.length)return;
  const rank={fatal:0,error:1,warning:2,info:3};rows=[...rows].sort((a,b)=>rank[a.severity]-rank[b.severity]);
  if(localStorage.getItem('printwatch-sound')!=='false')beep();
  if(localStorage.getItem('printwatch-error-popups')!=='false')for(const row of rows.slice(0,3))errorShowPopup(row);
  if('Notification'in window&&Notification.permission==='granted'&&localStorage.getItem('printwatch-notifications')==='true'){
    const first=rows[0];
    try{
      const notice=new Notification(rows.length>1?`${rows.length} new printer / app alerts`:first.code||first.title,{body:first.message,tag:'printwatch-'+first.id});
      notice.onclick=()=>{window.focus();location.hash='errors';notice.close();};
    }catch{ /* In-page notifications remain available. */ }
  }
}
function errorShowPopup(row){
  if(errorPopups.has(row.id))return;
  const mount=errorEl('error-notification-stack');
  while(errorPopups.size>=3){const [id,node]=errorPopups.entries().next().value;node.remove();errorPopups.delete(id);}
  const popup=errorNode('article','error-popup '+row.severity);popup.setAttribute('role','alert');
  const top=errorNode('div','error-popup-heading');top.append(errorBadge(row.severity==='fatal'?'Critical':row.severity,row.severity));
  const dismiss=errorNode('button','error-popup-dismiss','×');dismiss.type='button';dismiss.setAttribute('aria-label','Dismiss this popup');
  dismiss.addEventListener('click',()=>{popup.remove();errorPopups.delete(row.id);});top.append(dismiss);
  popup.append(top,errorNode('strong','',row.code||row.title),errorNode('p','',row.message));
  const actions=errorNode('div','error-popup-actions');
  const view=errorNode('a','text-link','View errors');view.href='#errors';actions.append(view);
  const guide=errorGuide(row.guide_url,'Troubleshoot ↗');if(guide)actions.append(guide);
  if(!row.test){const ack=errorNode('button','text-link','Acknowledge');ack.type='button';ack.addEventListener('click',()=>withBusy(ack,()=>errorAcknowledge(row.id)));actions.append(ack);}
  popup.append(actions);mount.append(popup);errorPopups.set(row.id,popup);
}
async function errorsRefresh(){
  if(errorRequest)return errorRequest;
  errorRequest=(async()=>{
    const data=await api('/api/errors');const fresh=[];
    for(const row of [...data.incidents].sort((a,b)=>b.first_seen-a.first_seen)){
      if(!errorSeen.has(row.id)&&!row.acknowledged_at&&row.severity!=='info'&&!row.other_printer&&(errorInitialized||row.active))fresh.push(row);
      errorSeen.add(row.id);
    }
    // First load only announces current faults, never a backlog of old events.
    errorData=data;errorInitialized=true;
    try{localStorage.setItem('printwatch-errors-seen',JSON.stringify([...errorSeen].slice(-700)));}catch{}
    errorRenderSummary({...data,active:data.incidents.filter(row=>row.active)});errorRenderList();
    errorEl('errors-code-count').textContent=(data.catalog.print_codes+data.catalog.hms_codes).toLocaleString();
    errorEl('errors-catalog-version').textContent=`Bambu English · v${data.catalog.version}`;
    errorEl('errors-status').textContent=data.warning||'Incident history is saved locally. Acknowledgment only marks a notification read.';
    for(const [id,node]of errorPopups){const row=data.incidents.find(r=>r.id===id);if(row?.acknowledged_at){node.remove();errorPopups.delete(id);}else if(row&&!row.active&&!row.recorded_event&&!node.querySelector('.error-popup-resolved'))node.append(errorNode('small','error-popup-resolved',row.source==='printer'?'Printer has reported this fault cleared.':'This component has recovered.'));}
    errorNotify(fresh);return data;
  })().catch(error=>{errorEl('errors-status').textContent='Error center unavailable: '+error.message;}).finally(()=>errorRequest=null);
  return errorRequest;
}
function errorsRenderState(state){if(state.errors)errorRenderSummary(state.errors);errorPreferenceSync();}
['errors-filter-state','errors-filter-severity','errors-filter-source'].forEach(id=>errorEl(id).addEventListener('change',errorRenderList));
errorEl('errors-filter-query').addEventListener('input',errorRenderList);
errorEl('errors-refresh').addEventListener('click',errorsRefresh);
errorEl('errors-ack-all').addEventListener('click',()=>withBusy(errorEl('errors-ack-all'),async()=>{await api('/api/errors/acknowledge-all',{method:'POST'});await errorsRefresh();toast('Notifications acknowledged. Printer faults are unchanged.');}));
errorEl('errors-popups').addEventListener('change',event=>localStorage.setItem('printwatch-error-popups',String(event.target.checked)));
errorEl('errors-sound').addEventListener('change',event=>{
  localStorage.setItem('printwatch-sound',String(event.target.checked));document.getElementById('sound-enabled').checked=event.target.checked;if(event.target.checked)beep();
});
errorEl('errors-desktop-alerts').addEventListener('click',()=>document.getElementById('enable-notifications').click());
errorEl('errors-test-alert').addEventListener('click',()=>errorNotify([{id:'test-'+Date.now(),title:'Test notification',message:'Popup and sound test. No printer fault was created and no printer command was sent.',severity:'warning',test:true}]));
errorEl('errors-update-catalog').addEventListener('click',()=>withBusy(errorEl('errors-update-catalog'),async()=>{await api('/api/errors/catalog/refresh',{method:'POST'});await errorsRefresh();toast('Official Bambu code library updated.');}));
errorEl('errors-lookup-form').addEventListener('submit',event=>{
  event.preventDefault();withBusy(errorEl('errors-lookup-button'),async()=>{
    const query=errorEl('errors-lookup-query').value.trim();let rows;
    const code=query.replace(/^HMS[_ -]*(?:ERR[_ -]*|WARN[_ -]*)?/i,'').replace(/^0x/i,'').replace(/[-_\s]/g,'');
    if(/^(?:[a-f0-9]{8}|[a-f0-9]{16})$/i.test(code)){
      const row=await api('/api/errors/lookup?code='+encodeURIComponent(query));rows=[row];errorEl('errors-lookup-status').textContent=row.known?'Official catalog match.':'Not in this snapshot. Use the official lookup link.';
    }else{
      const data=await api('/api/errors/search?q='+encodeURIComponent(query));rows=data.results;errorEl('errors-lookup-status').textContent=`${data.total} matches${data.total>60?' · first 60 shown':''}`;
    }
    errorEl('errors-lookup-results').replaceChildren(...rows.map(row=>errorCard(row,true)));
    if(!rows.length)errorEl('errors-lookup-results').append(errorEmpty('No match. Try the complete code or a shorter description.'));
  });
});
// Unlock audio silently on an actual interaction; never promise autoplay before it.
function errorUnlockAudio(){
  if(localStorage.getItem('printwatch-sound')==='false')return;
  try{audioContext||=new(window.AudioContext||window.webkitAudioContext)();audioContext.resume();}catch{}
}
document.addEventListener('pointerdown',errorUnlockAudio,{once:true});
document.addEventListener('keydown',errorUnlockAudio,{once:true});
window.addEventListener('storage',event=>{
  if(['printwatch-sound','printwatch-error-popups'].includes(event.key))errorPreferenceSync();
  if(event.key==='printwatch-errors-seen'){try{for(const id of JSON.parse(event.newValue||'[]'))errorSeen.add(id);}catch{}}
});
window.addEventListener('hashchange',()=>{if(location.hash==='#errors')errorsRefresh();});
window.P1SErrors={render:errorsRenderState,refresh:errorsRefresh};
errorPreferenceSync();errorsRefresh();setInterval(errorsRefresh,4000);
if(typeof currentState!=='undefined'&&currentState)errorsRenderState(currentState);

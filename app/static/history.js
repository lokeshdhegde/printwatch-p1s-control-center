'use strict';
// Read-only local event history. No printer-control requests.
(function(){
  const el=id=>document.getElementById(id),sourceNames={detection:'Failure detection',bed_guard:'Bed guard',power_recovery:'Power recovery',lighting:'Chamber lighting',manual:'Manual control',monitor:'Monitoring',app:'App'};
  const outcomes={triggered:'Triggered',requested:'Command requested',confirmed:'Confirmed',unconfirmed:'Not confirmed',delivered:'Delivered',blocked:'Blocked',recorded:'Recorded only',passed:'Check passed',skipped:'Check skipped',waiting:'Waiting',enabled:'Enabled',disabled:'Disabled'};
  const node=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=String(text);return n;};
  let offset=0,lastFilters='',request=null,queued=false,renderKey='';
  const limit=50;
  const timestamp=at=>new Date(at*1000).toLocaleString([],{year:'numeric',month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'});
  const percent=value=>typeof value==='number'&&Number.isFinite(value)?(value*100).toFixed(1)+'%':null;
  function filters(){
    const values={category:eventFilter,source:el('history-source').value,outcome:el('history-outcome').value,search:el('history-search').value.trim()};
    for(const [id,key,next] of [['history-from','since',false],['history-until','until',true]]){
      const raw=el(id).value;if(!raw)continue;const date=new Date(raw+'T00:00:00');if(next)date.setDate(date.getDate()+1);if(Number.isFinite(date.getTime()))values[key]=date.getTime()/1000;
    }
    return values;
  }
  function addRow(list,label,value){
    if(value===undefined||value===null||value==='')return;
    list.append(node('dt','',label),node('dd','',Array.isArray(value)?value.join(' '):typeof value==='boolean'?(value?'Yes':'No'):value));
  }
  function details(event){
    const h=event.payload?.history,box=node('details','history-details'),summary=node('summary','','Why, evidence & outcome');box.append(summary);
    const body=node('div','history-detail-body');box.append(body);
    if(!h){body.append(node('p','field-help','This older entry has its original message and timestamp. Detailed trigger evidence was not recorded at the time.'));return box;}
    body.append(node('p','history-reason',h.reason||event.detail));
    const list=node('dl','history-facts'),print=h.print||{},e=h.evidence||{};
    addRow(list,'When',timestamp(event.at));addRow(list,'Source',sourceNames[h.source]||'App');addRow(list,'Action',String(h.action||'').replaceAll('_',' '));
    addRow(list,'Outcome',outcomes[h.outcome]||h.outcome);addRow(list,'Print file',print.filename);addRow(list,'State at trigger',print.state);
    addRow(list,'Layer',print.layer==null?null:`${print.layer}${print.total_layers==null?'':' / '+print.total_layers}${print.layer_fresh===false?' · last reported':''}`);
    addRow(list,'Progress',print.progress==null?null:print.progress+'%');addRow(list,'Print stage',h.stage?.name);
    addRow(list,'Nozzle at trigger',print.nozzle_temp==null?null:`${print.nozzle_temp} / ${print.nozzle_target??'—'} °C`);
    addRow(list,'Bed at trigger',print.bed_temp==null?null:`${print.bed_temp} / ${print.bed_target??'—'} °C`);
    if(h.temperature_field_ages)for(const [key,value] of Object.entries(h.temperature_field_ages))addRow(list,key.replaceAll('_',' ')+' report age',value==null?'Not reported in this connection':value+'s');
    addRow(list,'Fresh printer report',print.fresh);addRow(list,'Armed at trigger',e.armed_at_trigger??h.monitoring?.armed);
    addRow(list,'Failure class',e.failure_class);addRow(list,'Pause confidence',percent(e.confidence));addRow(list,'Required confidence',percent(e.threshold));
    addRow(list,'Matching frames',e.frames==null?null:`${e.frames} / ${e.required_frames} required`);
    addRow(list,'Sustained duration',e.duration_seconds==null?null:`${e.duration_seconds}s / ${e.minimum_seconds}s required`);
    addRow(list,'Detection engine',e.engine);addRow(list,'Frame age',e.frame_age_seconds==null?null:e.frame_age_seconds+'s');
    addRow(list,'First-layer guard',e.first_layer_guard);addRow(list,'Bed view',e.visual_state);addRow(list,'Bed comparison',e.visual_message);
    addRow(list,'Changed bed area',e.difference_percent==null?null:e.difference_percent+'%');addRow(list,'Bed sensitivity',e.difference_threshold==null?null:e.difference_threshold+'%');
    addRow(list,'Clear frames',e.clear_frames==null?null:`${e.clear_frames} / ${e.required_clear_frames}`);
    addRow(list,'Clear duration',e.clear_seconds==null?null:`${e.clear_seconds}s / ${e.required_clear_seconds}s`);addRow(list,'Resume mode',e.resume_mode);
    addRow(list,'Power-loss prompt confirmed',e.power_loss_confirmed);addRow(list,'Saved progress',e.saved_progress==null?null:e.saved_progress+'%');addRow(list,'Saved layer',e.saved_layer);
    addRow(list,'Stable reports',e.stable_reports==null?null:`${e.stable_reports}${e.required_stable_reports==null?'':' / '+e.required_stable_reports+' required'}`);
    addRow(list,'Stable duration',e.stable_seconds==null?null:e.stable_seconds+'s');addRow(list,'Required stable duration',e.required_stable_seconds==null?null:e.required_stable_seconds+'s');
    addRow(list,'Restored progress',e.current_progress==null?null:e.current_progress+'%');addRow(list,'Restored layer',e.current_layer);
    addRow(list,'Recovery blockers',e.blockers);
    addRow(list,'Resume attempts',e.attempt_count==null?null:`${e.attempt_count} / ${e.max_attempts??'—'} total`);
    addRow(list,'Next recovery check',e.next_retry_at==null?null:timestamp(e.next_retry_at));
    addRow(list,'Previous attempt result',e.last_error);
    if(e.saved_heater_targets){addRow(list,'Saved nozzle target',e.saved_heater_targets.nozzle+' °C');addRow(list,'Saved bed target',e.saved_heater_targets.bed+' °C');}
    addRow(list,'Camera source',e.camera_kind);addRow(list,'Camera reconnects',e.reconnect_count);addRow(list,'Retry delay',e.retry_seconds==null?null:e.retry_seconds+'s');
    addRow(list,'Reported chamber light',e.reported_light);
    addRow(list,'Command blockers',e.command_blockers);addRow(list,'Printer confirmation',h.result?.confirmed);addRow(list,'Command result',h.result?.message);
    if(e.control)for(const [key,value] of Object.entries(e.control))addRow(list,key.replaceAll('_',' '),value);
    body.append(list);
    const copy=node('button','text-link','Copy event details');copy.type='button';copy.addEventListener('click',async()=>{try{await navigator.clipboard.writeText(JSON.stringify(event,null,2));toast('Event details copied.');}catch{toast('Use Export history to save the details.',true);}});body.append(copy);
    return box;
  }
  function card(event,opened){
    const h=event.payload?.history,article=node('article','event-card history-card');article.dataset.eventId=event.id;
    const main=node('div','event-content'),meta=node('div','event-meta');
    meta.append(node('span','badge',sourceNames[h?.source||event.source]||event.kind));
    if(h?.outcome||event.outcome)meta.append(node('span','history-outcome '+(h?.outcome||event.outcome),outcomes[h?.outcome||event.outcome]||event.outcome));
    main.append(meta,node('h3','',event.title),node('p','',event.detail));
    if(h?.print?.filename)main.append(node('span','history-print-name',h.print.filename));
    const disclosure=details(event);disclosure.open=opened;main.append(disclosure);article.append(main);
    const aside=node('div','history-card-aside'),time=node('time','',timestamp(event.at));time.dateTime=new Date(event.at*1000).toISOString();aside.append(time);
    if(event.image_url&&/^\/api\/images\/[a-f0-9]{32}\.jpg$/.test(event.image_url)){
      const open=node('button','history-snapshot');open.type='button';open.setAttribute('aria-label','Open event snapshot');
      const img=node('img','event-thumb');img.src=event.image_url;img.alt='Frame saved at this event';img.loading='lazy';open.append(img);
      open.addEventListener('click',()=>{el('snapshot-title').textContent=event.title;el('snapshot-image').src=event.image_url;el('snapshot-detail').textContent=event.detail;el('snapshot-dialog').showModal();});aside.append(open);
    }
    article.append(aside);return article;
  }
  function render(data){
    const signature=JSON.stringify(data);if(signature===renderKey)return;renderKey=signature;
    const opened=new Set([...el('events-list').querySelectorAll('.history-details[open]')].map(n=>n.closest('[data-event-id]').dataset.eventId));
    el('events-list').replaceChildren(...data.items.map(event=>card(event,opened.has(event.id))));
    if(!data.items.length)el('events-list').append(node('div','event-empty','No saved events match these filters.'));
    el('history-count').textContent=data.total?`${offset+1}–${offset+data.items.length} of ${data.total.toLocaleString()} saved entries`:'No matching entries';
    el('history-prev').disabled=offset===0;el('history-next').disabled=offset+limit>=data.total;
  }
  async function refresh(){
    if(activeView!=='events')return;
    if(request){queued=true;return request;}
    const values=filters(),key=JSON.stringify(values);if(key!==lastFilters){offset=0;lastFilters=key;}
    const query=new URLSearchParams({...values,limit,offset});el('history-status').textContent='';
    request=(async()=>{
      try{const data=await api('/api/events/history?'+query);if(key===JSON.stringify(filters())){if(!data.items.length&&offset>0){offset=0;queued=true;}else render(data);}}
      catch(error){el('history-status').textContent='History could not be loaded: '+error.message;}
      finally{request=null;if(queued){queued=false;refresh();}}
    })();return request;
  }
  let debounce;
  el('history-search').addEventListener('input',()=>{clearTimeout(debounce);debounce=setTimeout(refresh,250);});
  for(const id of ['history-source','history-outcome','history-from','history-until'])el(id).addEventListener('change',refresh);
  el('history-prev').addEventListener('click',()=>{if(request)return;offset=Math.max(0,offset-limit);refresh();});
  el('history-next').addEventListener('click',()=>{if(request)return;offset+=limit;refresh();});
  el('history-refresh').addEventListener('click',refresh);
  el('history-clear-filters').addEventListener('click',()=>{for(const id of ['history-search','history-from','history-until'])el(id).value='';el('history-source').value='all';el('history-outcome').value='all';eventFilter='all';document.querySelectorAll('#view-events [data-filter]').forEach(button=>button.classList.toggle('active',button.dataset.filter==='all'));offset=0;refresh();});
  el('history-timezone').textContent=Intl.DateTimeFormat().resolvedOptions().timeZone;
  window.P1SHistory={refresh};refresh();
})();

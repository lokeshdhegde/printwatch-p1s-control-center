'use strict';

// This workspace observes the existing state and API client. It never opens a
// second telemetry connection, publishes MQTT or captures request/response bodies.
let developerState=null;
let developerText='';
let developerJsonSignature='';
let developerEventSignature='';
let developerObservedSignature='';
let developerObservedAt=null;
const developerApiRecords=[];
const developerSecretKey=/(?:password|passwd|(?:^|_)token$|^access_code$|^secret$|^credential$|^authorization$|private[_-]?key|api[_-]?key|aes[_-]?key|cert_pem)/i;

function developerEscape(value){
  return String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
}

function developerSanitize(value,path=''){
  if(Array.isArray(value))return value.map((item,index)=>developerSanitize(item,path+'.'+index));
  if(value && typeof value==='object'){
    const result=Object.create(null);
    for(const [key,item] of Object.entries(value)){
      result[key]=developerSecretKey.test(key)?'[redacted]':developerSanitize(item,path+'.'+key);
    }
    return result;
  }
  if(typeof value==='string' && /^[a-z][a-z0-9+.-]*:\/\//i.test(value)){
    try{
      const url=new URL(value);
      url.username='';url.password='';url.hash='';
      if(path==='.settings.camera.url'){
        // Camera addresses are intentionally retained in the settings editor;
        // their path itself may contain an access token, so hide it here.
        return `${url.protocol}//${url.host}/[configured camera path]`;
      }
      for(const key of [...url.searchParams.keys()]){
        if(developerSecretKey.test(key))url.searchParams.set(key,'[redacted]');
      }
      return url.toString();
    }catch{return '[invalid URL]';}
  }
  return value;
}

function developerValueCount(value){
  if(Array.isArray(value))return value.reduce((count,item)=>count+developerValueCount(item),0);
  if(value && typeof value==='object')return Object.values(value).reduce((count,item)=>count+developerValueCount(item),0);
  return 1;
}

function developerFilter(value,query,path=''){
  if(!query || path.toLowerCase().includes(query))return value;
  if(Array.isArray(value)){
    // Retain matching arrays intact: dropping entries would change tray IDs,
    // positional settings and other indexed meanings in the displayed JSON.
    return JSON.stringify(value).toLowerCase().includes(query)?value:undefined;
  }
  if(value && typeof value==='object'){
    const result=Object.create(null);
    for(const [key,item] of Object.entries(value)){
      const match=developerFilter(item,query,path?path+'.'+key:key);
      if(match!==undefined)result[key]=match;
    }
    return Object.keys(result).length?result:undefined;
  }
  return String(value).toLowerCase().includes(query)?value:undefined;
}

function developerHighlight(text){
  // Tokens and gaps are escaped before inserting only our own span elements.
  const tokens=/"(?:\\.|[^"\\])*"(?:\s*:)?|\b(?:true|false|null)\b|-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b/g;
  let result='',cursor=0;
  for(const match of text.matchAll(tokens)){
    result+=developerEscape(text.slice(cursor,match.index));
    const token=match[0];
    const kind=token.startsWith('"')?(token.trimEnd().endsWith(':')?'key':'string'):token==='null'?'null':/^(true|false)$/.test(token)?'boolean':'number';
    result+=`<span class="json-${kind}">${developerEscape(token)}</span>`;
    cursor=match.index+token.length;
  }
  return result+developerEscape(text.slice(cursor));
}

function developerRenderJson(){
  const mount=document.querySelector('#developer-json');
  if(!mount || !developerState)return;
  const source=document.querySelector('#developer-source')?.value || 'print';
  const data=source==='state'?developerState:source==='info'?(developerState.printer?.telemetry?.reported_info || {}):(developerState.printer?.telemetry?.reported || {});
  const safe=developerSanitize(data);
  const query=(document.querySelector('#developer-search')?.value || '').trim().toLowerCase();
  const filtered=developerFilter(safe,query);
  const text=filtered===undefined?'':JSON.stringify(filtered,null,2);
  const signature=source+'\n'+query+'\n'+text;
  if(signature!==developerJsonSignature){
    developerJsonSignature=signature;developerText=text;
    if(text)mount.innerHTML=developerHighlight(text);
    else mount.textContent='No matching reported fields. Try another key or value.';
    const copy=document.querySelector('#developer-copy');if(copy)copy.disabled=!text;
  }
  const total=developerValueCount(safe),shown=filtered===undefined?0:developerValueCount(filtered);
  const count=document.querySelector('#developer-field-count');
  if(count){
    count.textContent=query?`${shown} of ${total} values · matching branches`:`${total} reported values`;
    count.title=query?'Matching arrays retain all original entries and their order.':'Sanitized merged state. This is not MQTT packet history.';
  }
  const observedSignature=source+'\n'+JSON.stringify(safe);
  if(observedSignature!==developerObservedSignature){
    developerObservedSignature=observedSignature;
    const age=developerState.printer?.status_age_seconds;
    developerObservedAt=Date.now()-(source!=='state' && Number.isFinite(age)?age*1000:0);
  }
  const observed=document.querySelector('#developer-observed-at');
  if(observed)observed.textContent=developerObservedAt?`Observed ${new Date(developerObservedAt).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'})}${developerState.printer?.fresh?'':' · stale / offline'}`:'Waiting for reported state';
}

function developerRenderApi(){
  const mount=document.querySelector('#api-diagnostics-list');if(!mount)return;
  const recent=developerApiRecords.slice(-16).reverse();
  mount.innerHTML=recent.length?recent.map(record=>`<div class="api-diagnostic-row ${record.ok?'is-success':'is-error'}"><span class="diag-method">${developerEscape(record.method)}</span><code class="diag-path">${developerEscape(record.path)}</code><span class="diag-status">${record.ok?'OK':'Failed'}</span><span class="diag-duration">${Math.round(record.duration)} ms</span></div>`).join(''):'<div class="developer-empty">Requests made by this page will appear here. Bodies and credentials are not recorded.</div>';
}

function developerRenderEvents(){
  const mount=document.querySelector('#developer-events-list');if(!mount)return;
  const rows=typeof eventsCache==='undefined'?[]:eventsCache.slice(0,10);
  const signature=JSON.stringify(rows.map(event=>[event.id,event.kind,event.title,event.detail,event.at]));
  if(signature===developerEventSignature)return;
  developerEventSignature=signature;
  mount.innerHTML=rows.length?rows.map(event=>`<article class="developer-log-row ${['error','warning'].includes(event.kind)?'is-warning':''}"><time>${developerEscape(new Date(event.at*1000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'}))}</time><span class="developer-log-kind">${developerEscape(event.kind)}</span><div><strong>${developerEscape(event.title)}</strong>${event.detail?`<p>${developerEscape(event.detail)}</p>`:''}</div></article>`).join(''):'<div class="developer-empty">No recorded application events yet.</div>';
}

function renderDeveloper(state){
  developerState=state;
  const serial=state.settings?.printer?.serial;
  const report=document.querySelector('#developer-topic-report'),request=document.querySelector('#developer-topic-request');
  if(report)report.textContent=serial?`device/${serial}/report`:'No printer selected';
  if(request)request.textContent=serial?`device/${serial}/request`:'No printer selected';
  developerRenderJson();developerRenderApi();developerRenderEvents();
}

if(typeof api==='function'){
  const developerOriginalApi=api;
  api=async function(path,options={}){
    const started=performance.now();let ok=false;
    try{const result=await developerOriginalApi(path,options);ok=true;return result;}
    finally{
      let safePath='[application request]';
      try{
        const url=new URL(String(path),location.origin);
        if(url.origin===location.origin && url.pathname.startsWith('/api/'))safePath=url.pathname;
      }catch{/* Never retain arbitrary URLs or their query credentials. */}
      developerApiRecords.push({method:String(options?.method || 'GET').toUpperCase(),path:safePath,ok,duration:performance.now()-started});
      if(developerApiRecords.length>64)developerApiRecords.splice(0,developerApiRecords.length-64);
      developerRenderApi();
    }
  };
}

function developerInitialize(){
  document.querySelector('#developer-source')?.addEventListener('change',developerRenderJson);
  document.querySelector('#developer-search')?.addEventListener('input',developerRenderJson);
  document.querySelector('#developer-copy')?.addEventListener('click',async()=>{
    if(!developerText)return;
    try{await navigator.clipboard.writeText(developerText);if(typeof toast==='function')toast('Sanitized displayed JSON copied.');}
    catch{
      const mount=document.querySelector('#developer-json');
      if(mount){const selection=window.getSelection(),range=document.createRange();range.selectNodeContents(mount);selection.removeAllRanges();selection.addRange(range);}
      if(typeof toast==='function')toast('Select and copy the displayed JSON.');
    }
  });
  developerRenderApi();
  if(typeof currentState!=='undefined' && currentState)renderDeveloper(currentState);
}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',developerInitialize,{once:true});
else developerInitialize();

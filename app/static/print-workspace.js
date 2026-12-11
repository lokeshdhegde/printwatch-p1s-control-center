'use strict';
(function(){
  const el=id=>document.getElementById(id),pageSize=40;
  const node=(tag,cls,text)=>{const item=document.createElement(tag);if(cls)item.className=cls;if(text!==undefined)item.textContent=text;return item;};
  const link=(label,href,cls='button small')=>{const item=node('a',cls,label);item.href=href;return item;};
  const button=(label,handler)=>{const item=node('button','button small',label);item.type='button';item.addEventListener('click',()=>handler(item));return item;};
  const localId=id=>typeof id==='string' && /^[0-9a-f]{32}$/.test(id);
  const plateNumber=value=>Number.isInteger(Number(value))&&Number(value)>0&&Number(value)<=999?Number(value):null;
  const reviewLink=(id,plate)=>'#files?'+new URLSearchParams({file:id,...(plateNumber(plate)?{plate:String(plate)}:{})});
  const sdLink=path=>{
    const end=path.lastIndexOf('/');
    return '#files?'+new URLSearchParams({sd:path.slice(0,end)||'/',name:path.slice(end+1)});
  };
  const formatDate=new Intl.DateTimeFormat(undefined,{dateStyle:'medium',timeStyle:'short'});
  let offset=0,historyBusy=false,historyRows=[],sdPath='/',sdParent=null,sdBusy=false,pendingTransfer=null,sdIntent=null,routeVersion=0;

  function duration(value){
    if(!Number.isFinite(value)||value<0)return null;
    const minutes=Math.round(value/60),hours=Math.floor(minutes/60);
    return hours?hours+'h '+minutes%60+'m':minutes?minutes+' min':'<1 min';
  }
  function setHistoryAvailability(){
    el('print-history-list').querySelectorAll('[data-reprint-sd]').forEach(item=>{if(!item.classList.contains('busy')){item.disabled=!studioReady();item.title=item.disabled?'Connect the saved printer through Local LAN to import this SD copy.':'Import this SD file and review the sliced plate.';}});
  }
  function renderHistory(data){
    const list=el('print-history-list'),total=data.total;
    historyRows=data.items;
    list.replaceChildren();
    el('print-history-count').textContent=String(total);
    if(!historyRows.length){
      const empty=node('div','print-history-empty');
      empty.append(node('strong','','No completed prints recorded yet'),node('p','','Completed jobs appear here once Printwatch observes them. Files on the SD card are listed separately in Files & Storage.'),link('Files & Storage','#files'));
      list.append(empty);
    }
    for(const row of historyRows){
      const item=node('article','print-history-row'),name=node('div','print-history-name'),actions=node('div','print-history-actions');
      const title=row.filename||'Unnamed print',hasFile=localId(row.file_id),sd=typeof row.sd_path==='string'&&row.sd_path.startsWith('/')?row.sd_path:null;
      const heading=hasFile?link(title,reviewLink(row.file_id,row.plate),'print-history-file-link'):sd?link(title,sdLink(sd),'print-history-file-link'):node('strong','',title);
      const completed=new Date(row.completed_at*1000);
      const at=Number.isFinite(row.completed_at)&&Number.isFinite(completed.getTime())?formatDate.format(completed):null;
      const meta=[at,duration(row.duration_seconds),plateNumber(row.plate)?'Plate '+row.plate:null,typeof row.material==='string'?row.material:null,Number.isFinite(row.weight_g)?'~'+row.weight_g+' g':null].filter(Boolean);
      name.append(heading,node('small','',meta.join(' · ')));
      if(hasFile)actions.append(link('Download','/api/print-files/'+encodeURIComponent(row.file_id)+'/download'));
      if(sd)actions.append(link('SD folder',sdLink(sd)));
      if(hasFile||sd){
        const reprint=button('Print again',item=>withBusy(item,async()=>{
          if(hasFile){location.hash=reviewLink(row.file_id,row.plate);return;}
          await importForReview(sd,plateNumber(row.plate));
        }));
        reprint.title='Review the file and plate before starting another print.';
        if(!hasFile)reprint.dataset.reprintSd='true';
        actions.append(reprint);
      }else actions.append(link('Find file to reprint','#files?'+new URLSearchParams({sd:'/cache',name:title})));
      item.append(name,actions);list.append(item);
    }
    const pager=el('print-history-pager');
    pager.hidden=total<=pageSize;
    el('print-history-prev').disabled=offset<=0;
    el('print-history-next').disabled=offset+historyRows.length>=total;
    el('print-history-range').textContent=total?(offset+1)+'–'+(offset+historyRows.length)+' of '+total:'';
    setHistoryAvailability();
  }
  async function loadHistory(){
    if(historyBusy)return;
    historyBusy=true;el('print-history-refresh').disabled=true;
    try{
      const data=await api('/api/print-history?limit='+pageSize+'&offset='+offset);
      renderHistory(data);
    }catch(error){
      el('print-history-list').replaceChildren(node('p','telemetry-empty',error.message));
      el('print-history-count').textContent='—';el('print-history-pager').hidden=true;
    }finally{historyBusy=false;el('print-history-refresh').disabled=false;}
  }
  function sizeText(size){
    if(!Number.isFinite(size))return '—';
    if(size>=1024*1024)return (size/(1024*1024)).toFixed(1)+' MB';
    if(size>=1024)return Math.round(size/1024)+' KB';
    return size+' B';
  }
  async function browseSD(path='/',highlight=''){
    if(sdBusy)return;
    const status=el('sd-browser-status'),list=el('printer-sd-files');
    el('sd-browser').hidden=false;
    if(!studioReady()){status.textContent='Connect the saved printer through Local LAN to browse its SD card.';return;}
    sdBusy=true;el('refresh-sd-files').classList.add('busy');el('refresh-sd-files').disabled=true;el('sd-browser-up').disabled=true;
    list.replaceChildren();status.textContent='Reading SD folder…';
    try{
      const data=await api('/api/printer/sd-files?'+new URLSearchParams({path}));
      sdPath=data.path;sdParent=data.parent;
      el('sd-browser-path').textContent=sdPath;
      status.textContent=data.truncated?'Showing the first '+data.entries.length+' entries.':'';
      if(!data.entries.length)list.append(node('p','field-help','This folder is empty.'));
      for(const entry of data.entries){
        const row=node('div','sd-browser-row');
        if(entry.kind==='directory')row.append(button(entry.name+' /',()=>browseSD(entry.path)),node('small','','Folder'));
        else{
          row.append(node('strong','',entry.name),node('small','',sizeText(entry.size)));
          if(entry.importable)row.append(button('Import',item=>withBusy(item,()=>importForReview(entry.path,null))));
        }
        if(entry.name===highlight&&entry.kind==='file')row.classList.add('is-highlighted');
        list.append(row);
      }
      if(highlight&&!data.entries.some(entry=>entry.name===highlight))status.textContent='The history file was not found in this folder.';
    }catch(error){status.textContent=error.message;}
    finally{sdBusy=false;el('refresh-sd-files').classList.remove('busy');stateUpdated();}
  }
  async function importForReview(path,plate){
    if(!studioReady())throw new Error('Connect the saved printer through Local LAN to import an SD file.');
    const transfer=await api('/api/printer/sd-files/import',{method:'POST',body:{path}});
    if(!localId(transfer.file_id))throw new Error('The import did not return a local file.');
    pendingTransfer={id:transfer.file_id,plate};
    clearPrintSelection('Importing the selected SD file for review…');
    location.hash='#files';
    toast('Importing from the SD card. Review the file before starting.');
    await refreshPrintFiles(true);
  }
  function libraryUpdated(snapshot){
    if(!pendingTransfer||activeView!=='files')return;
    if(selectedPrintId!==null){pendingTransfer=null;return;}
    const pending=pendingTransfer,transfer=snapshot.transfer;
    const record=snapshot.files.find(file=>file.id===pending.id);
    if(record&&!(transfer?.file_id===pending.id&&transfer.status==='downloading')){
      pendingTransfer=null;
      selectPrintFile(record.id,{review:true,plate:pending.plate});
      toast(record.needs_slicing?'Imported. Slice this file before printing.':'Imported. Review the sliced plate and print settings.');
    }else if(transfer?.file_id===pending.id&&transfer.status==='failed'){
      pendingTransfer=null;el('print-file-summary').textContent='The SD import failed. Select a file or try importing again.';
    }else if(transfer&&transfer.file_id!==pending.id){
      pendingTransfer=null;el('print-file-summary').textContent='The selected SD file is no longer being imported.';
    }
  }
  function stateUpdated(){
    setHistoryAvailability();
    if(!sdBusy){
      el('refresh-sd-files').disabled=!studioReady();
      el('sd-browser-up').disabled=!studioReady()||sdParent===null;
    }
    if(sdIntent&&activeView==='files'&&studioReady()&&!sdBusy){
      const request=sdIntent;sdIntent=null;browseSD(request.path,request.name);
    }
  }
  async function route(){
    const version=++routeVersion;
    sdIntent=null;
    if(activeView==='print-history'){offset=0;await loadHistory();return;}
    if(activeView!=='files')return;
    const params=new URLSearchParams(location.hash.split('?')[1]||''),id=params.get('file');
    if(localId(id)){
      pendingTransfer=null;clearPrintSelection('Opening the selected history file…');
      await refreshPrintFiles(true);
      if(version!==routeVersion||activeView!=='files')return;
      if(printLibrary.some(file=>file.id===id)){
        selectPrintFile(id,{review:true,plate:plateNumber(params.get('plate'))});
        el('print-file-summary').scrollIntoView({block:'nearest'});
      }else{clearPrintSelection('This local file is no longer available. Browse the SD card or import the sliced file again.');toast('The history file is unavailable.',true);}
    }else if(params.has('sd')){
      sdIntent={path:params.get('sd'),name:params.get('name')||''};
      el('sd-browser').hidden=false;
      el('sd-browser-status').textContent='Waiting for the local printer connection…';
      stateUpdated();
    }
  }
  el('print-history-refresh').addEventListener('click',loadHistory);
  el('print-history-prev').addEventListener('click',()=>{if(!historyBusy){offset=Math.max(0,offset-pageSize);loadHistory();}});
  el('print-history-next').addEventListener('click',()=>{if(!historyBusy){offset+=pageSize;loadHistory();}});
  el('refresh-sd-files').addEventListener('click',()=>browseSD(el('sd-browser').hidden?'/':sdPath));
  el('sd-browser-up').addEventListener('click',()=>{if(sdParent!==null)browseSD(sdParent);});
  window.P1SPrintWorkspace={stateUpdated,libraryUpdated};
  window.addEventListener('hashchange',route);
  route();
})();

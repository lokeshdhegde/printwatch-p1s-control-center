'use strict';
(function(){
  const M=window.P1SDashboardModel,$=id=>document.getElementById(id),grid=$('dashboard-grid');
  const cacheKey='p1s.dashboard.layout.v1';
  let saved=M.theme(),draft=null,editing=false,saving=false,undo=[],redo=[],selected='print',signature='',gesture=null;
  const nodes=new Map(),titleNodes=new Map();
  const label=id=>M.catalog.find(row=>row[0]===id)?.[1]||id;
  const escape=value=>String(value).replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const icon=name=>`<svg aria-hidden="true"><use href="/static/controller-icons.svg#${name}"/></svg>`;
  const announce=text=>{$('dashboard-layout-announcement').textContent=text;};
  const presetSelect=$('dashboard-layout-preset');
  presetSelect.replaceChildren(new Option('Choose a preset…',''),...M.presets.map(preset=>new Option(preset.name,preset.id)));
  const presetNote=$('dashboard-preset-note');
  function cache(layout){try{localStorage.setItem(cacheKey,JSON.stringify(layout));}catch{}}
  function titleFor(card){return card.title||label(card.id);}

  for(const [id,name] of M.catalog){
    const node=$('dashboard-'+id+'-slot');if(!node)continue;nodes.set(id,node);
    const heading=id==='print'?node.querySelector('.active-print-heading .eyebrow'):node.querySelector('.panel-heading h2');
    if(heading){
      if(id==='print')titleNodes.set(id,heading);
      else{
        const text=document.createElement('span');text.className='dashboard-card-title';
        [...heading.childNodes].filter(child=>child.nodeType===Node.TEXT_NODE).forEach(child=>child.remove());
        heading.appendChild(text);titleNodes.set(id,text);
      }
    }
    const tools=document.createElement('div');tools.className='dashboard-widget-tools';
    tools.innerHTML=`<button type="button" class="dashboard-drag-handle" data-layout-action="drag" aria-label="Drag ${name}; arrow keys move the card">${icon('move')}<span>${escape(name)}</span></button><div><button type="button" data-layout-action="earlier" aria-label="Move ${name} earlier" title="Move earlier">↑</button><button type="button" data-layout-action="later" aria-label="Move ${name} later" title="Move later">↓</button><button type="button" data-layout-action="options" aria-label="Edit ${name}" title="Title and size">${icon('settings-2')}</button><button type="button" data-layout-action="hide" aria-label="Hide ${name}" title="Hide card">${icon('x')}</button></div>`;
    node.prepend(tools);
    const resize=document.createElement('button');resize.type='button';resize.className='dashboard-resize-handle';resize.dataset.layoutAction='resize';
    resize.title='Drag to resize. Click for size options.';resize.setAttribute('aria-label','Resize '+name);resize.innerHTML=icon('expand');node.appendChild(resize);
  }

  function apply(layout){
    window.P1SConsole?.restoreWidgets();
    document.body.classList.toggle('dashboard-editing',editing);
    layout=window.P1SConsole?.presentation(layout)||layout;
    grid.dataset.density=layout.density;
    document.body.classList.toggle('dashboard-full-width',layout.canvas==='full');
    document.body.classList.toggle('dashboard-editing',editing);
    grid.classList.toggle('is-editing',editing);
    let position=grid.firstElementChild;
    layout.cards.forEach(card=>{
      const node=nodes.get(card.id);if(!node)return;
      if(node!==position)grid.insertBefore(node,position);
      position=node.nextElementSibling;
      node.hidden=!card.visible;node.dataset.autoHeight=String(card.height===null);
      node.style.setProperty('--widget-span',card.span);
      node.style.setProperty('--widget-tablet-span',card.span>6?12:6);
      node.style.setProperty('--widget-height',card.height===null?'auto':card.height+'px');
      node.classList.toggle('widget-narrow',card.span<=4);
      node.dataset.columns=String(card.span);
      const title=titleNodes.get(card.id);if(title&&title.textContent!==titleFor(card))title.textContent=titleFor(card);
      const grip=node.querySelector('.dashboard-drag-handle span');if(grip)grip.textContent=titleFor(card);
    });
    $('dashboard-layout-empty').hidden=layout.cards.some(card=>card.visible);
    $('dashboard-layout-density').value=layout.density;$('dashboard-layout-canvas').value=layout.canvas;
    $('dashboard-layout-undo').disabled=!undo.length;$('dashboard-layout-redo').disabled=!redo.length;
    $('dashboard-customize').hidden=editing;$('dashboard-editor').hidden=!editing;
    if($('dashboard-layout-dialog').open)renderManager();
    window.P1SConsole?.syncLayout();
  }
  function change(next,message='Layout preview updated.'){
    if(!editing||saving)return;
    next=M.normalize(next);if(JSON.stringify(next)===JSON.stringify(draft))return;
    undo.push(M.clone(draft));if(undo.length>40)undo.shift();redo=[];draft=next;apply(draft);
    $('dashboard-layout-status').textContent='Unsaved layout changes';announce(message);
  }
  function edit(){
    if(editing)return;const studio=window.P1SConsole?.isStudio();editing=true;draft=M.clone(studio?M.signal():saved);undo=[];redo=[];apply(draft);
    $('dashboard-layout-status').textContent='Changes are a preview until saved.';
    presetNote.textContent='Choose a starting point, then adjust any card. Presets change the layout only.';
    $('dashboard-layout-save').focus();
  }
  function cancel(){
    if(saving)return;
    if(gesture)endGesture(null,true);
    editing=false;draft=null;undo=[];redo=[];$('dashboard-layout-dialog').close();apply(saved);$('dashboard-customize').focus();
  }
  function setCard(id,patch){const next=M.clone(draft);Object.assign(next.cards.find(card=>card.id===id),patch);change(next);}
  function move(id,delta){
    const index=draft.cards.findIndex(card=>card.id===id);change(M.move(draft,id,index+delta),label(id)+' moved.');
  }
  function renderManager(){
    const list=$('dashboard-layout-card-list');list.replaceChildren();
    draft.cards.forEach((card,index)=>{
      const row=document.createElement('div');row.className='dashboard-card-row';row.dataset.selected=String(card.id===selected);
      const toggle=document.createElement('input');toggle.type='checkbox';toggle.checked=card.visible;toggle.setAttribute('aria-label','Show '+titleFor(card));
      toggle.addEventListener('change',()=>{setCard(card.id,{visible:toggle.checked});list.querySelector(`[data-card="${card.id}"] input`)?.focus();});
      const select=document.createElement('button');select.type='button';select.className='dashboard-card-select';select.textContent=titleFor(card);select.setAttribute('aria-pressed',String(card.id===selected));
      select.addEventListener('click',()=>{selected=card.id;renderManager();});
      row.append(toggle,select);
      for(const [delta,symbol,name] of [[-1,'↑','earlier'],[1,'↓','later']]){
        const button=document.createElement('button');button.type='button';button.textContent=symbol;button.title='Move '+name;button.setAttribute('aria-label','Move '+titleFor(card)+' '+name);button.disabled=delta<0?index===0:index===draft.cards.length-1;
        button.addEventListener('click',()=>{move(card.id,delta);list.querySelector(`[data-card="${card.id}"] .dashboard-card-select`)?.focus();});row.appendChild(button);
      }
      row.dataset.card=card.id;list.appendChild(row);
    });
    const card=draft.cards.find(card=>card.id===selected);if(!card)return;
    $('dashboard-card-type').textContent=label(card.id);$('dashboard-card-title').value=card.title;$('dashboard-card-title').placeholder=label(card.id);
    const widths=$('dashboard-card-span');widths.replaceChildren();
    for(let span=M.catalog.find(row=>row[0]===card.id)[4];span<=12;span++){
      const option=new Option(`${span} / 12${span===12?' · full width':span===6?' · half width':''}`,span);widths.add(option);
    }
    widths.value=card.span;$('dashboard-card-auto-height').checked=card.height===null;$('dashboard-card-height').disabled=card.height===null;$('dashboard-card-height').value=card.height||Math.max(180,Math.min(900,Math.round(nodes.get(card.id).getBoundingClientRect().height)||260));
  }
  function openOptions(id){edit();if(id)selected=id;renderManager();if(!$('dashboard-layout-dialog').open)$('dashboard-layout-dialog').showModal();}
  function history(direction){
    if(saving)return;
    const source=direction==='undo'?undo:redo,target=direction==='undo'?redo:undo;if(!source.length)return;
    target.push(M.clone(draft));draft=source.pop();apply(draft);$('dashboard-layout-status').textContent='Unsaved layout changes';
  }
  function endGesture(event,cancelled=false){
    if(!gesture)return;const current=gesture;gesture=null;
    document.body.classList.remove('dashboard-gesturing');grid.querySelectorAll('.is-dragging,.drop-before,.drop-after').forEach(node=>node.classList.remove('is-dragging','drop-before','drop-after'));
    $('dashboard-drag-label')?.remove();
    if(cancelled){apply(draft);return;}
    if(current.type==='resize'){
      if(current.moved){const next=M.clone(draft),card=next.cards.find(card=>card.id===current.id);card.span=current.span;card.height=current.height;change(next);}
      else openOptions(current.id);
    }else if(current.target){
      const remaining=draft.cards.filter(card=>card.id!==current.id),index=remaining.findIndex(card=>card.id===current.target)+(current.after?1:0);
      change(M.move(draft,current.id,index),label(current.id)+' moved.');
    }
  }
  grid.addEventListener('pointerdown',event=>{
    const handle=event.target.closest('[data-layout-action]'),node=handle?.closest('[data-widget]');
    if(!editing||saving||event.button!==0||!node||!['drag','resize'].includes(handle.dataset.layoutAction))return;
    event.preventDefault();handle.setPointerCapture(event.pointerId);
    const rect=node.getBoundingClientRect(),card=draft.cards.find(card=>card.id===node.dataset.widget);
    gesture={type:handle.dataset.layoutAction,id:card.id,startX:event.clientX,startY:event.clientY,width:rect.width,originalHeight:node.querySelector(':scope > .panel').getBoundingClientRect().height,span:card.span,height:card.height,moved:false,pointerId:event.pointerId};
  });
  grid.addEventListener('pointermove',event=>{
    if(!gesture||gesture.pointerId!==event.pointerId)return;
    const dx=event.clientX-gesture.startX,dy=event.clientY-gesture.startY;
    if(!gesture.moved&&Math.hypot(dx,dy)<6)return;
    gesture.moved=true;document.body.classList.add('dashboard-gesturing');
    if(gesture.type==='resize'){
      const gap=parseFloat(getComputedStyle(grid).columnGap)||16,column=(grid.getBoundingClientRect().width-gap*11)/12;
      gesture.span=Math.max(M.catalog.find(row=>row[0]===gesture.id)[4],Math.min(12,Math.round((gesture.width+dx+gap)/(column+gap))));
      gesture.height=Math.max(180,Math.min(900,Math.round((gesture.originalHeight+dy)/10)*10));
      const node=nodes.get(gesture.id);node.dataset.autoHeight='false';node.style.setProperty('--widget-span',gesture.span);node.style.setProperty('--widget-tablet-span',gesture.span>6?12:6);node.style.setProperty('--widget-height',gesture.height+'px');
    }else{
      nodes.get(gesture.id).classList.add('is-dragging');
      let pill=$('dashboard-drag-label');if(!pill){pill=document.createElement('div');pill.id='dashboard-drag-label';pill.textContent=titleFor(draft.cards.find(card=>card.id===gesture.id));document.body.appendChild(pill);}
      pill.style.left=event.clientX+14+'px';pill.style.top=event.clientY+14+'px';
      const target=document.elementFromPoint(event.clientX,event.clientY)?.closest('.dashboard-widget');
      grid.querySelectorAll('.drop-before,.drop-after').forEach(node=>node.classList.remove('drop-before','drop-after'));
      gesture.target=null;
      if(target&&target!==nodes.get(gesture.id)){
        const rect=target.getBoundingClientRect();gesture.after=event.clientY>rect.top+rect.height/2;gesture.target=target.dataset.widget;target.classList.add(gesture.after?'drop-after':'drop-before');
      }
      const edge=80;if(event.clientY<edge)window.scrollBy(0,-18);else if(event.clientY>innerHeight-edge)window.scrollBy(0,18);
    }
  });
  grid.addEventListener('pointerup',event=>endGesture(event));
  grid.addEventListener('pointercancel',event=>endGesture(event,true));
  grid.addEventListener('click',event=>{
    const action=event.target.closest('[data-layout-action]'),id=action?.closest('[data-widget]')?.dataset.widget;if(!editing||!id)return;
    if(action.dataset.layoutAction==='earlier')move(id,-1);
    if(action.dataset.layoutAction==='later')move(id,1);
    if(action.dataset.layoutAction==='options')openOptions(id);
    if(action.dataset.layoutAction==='hide')setCard(id,{visible:false});
    // Pointer resize opens options on pointerup; keyboard clicks have detail 0.
    if(action.dataset.layoutAction==='resize'&&event.detail===0)openOptions(id);
  });
  grid.addEventListener('keydown',event=>{
    if(!editing||!event.target.matches('.dashboard-drag-handle'))return;
    const id=event.target.closest('[data-widget]').dataset.widget;
    if(['ArrowUp','ArrowLeft','ArrowDown','ArrowRight'].includes(event.key)){event.preventDefault();move(id,['ArrowUp','ArrowLeft'].includes(event.key)?-1:1);event.target.focus();}
  });
  $('dashboard-customize').addEventListener('click',edit);$('dashboard-layout-empty-edit').addEventListener('click',()=>openOptions());
  $('dashboard-layout-cancel').addEventListener('click',cancel);
  $('dashboard-layout-undo').addEventListener('click',()=>history('undo'));$('dashboard-layout-redo').addEventListener('click',()=>history('redo'));
  presetSelect.addEventListener('change',event=>{
    const preset=M.presets.find(item=>item.id===event.target.value);if(!preset)return;
    change(M.preset(preset.id),preset.name+' layout preview. Save layout to keep it.');
    presetNote.textContent=preset.description+' Hidden cards keep operating. Save layout to keep this arrangement.';event.target.value='';
  });
  for(const key of ['density','canvas'])$('dashboard-layout-'+key).addEventListener('change',event=>{const next=M.clone(draft);next[key]=event.target.value;change(next);});
  $('dashboard-layout-cards').addEventListener('click',()=>openOptions());$('dashboard-layout-dialog-close').addEventListener('click',()=>$('dashboard-layout-dialog').close());
  $('dashboard-card-auto-height').addEventListener('change',event=>$('dashboard-card-height').disabled=event.target.checked);
  $('dashboard-card-options').addEventListener('submit',event=>{event.preventDefault();setCard(selected,{title:$('dashboard-card-title').value.trim(),span:Number($('dashboard-card-span').value),height:$('dashboard-card-auto-height').checked?null:Number($('dashboard-card-height').value)});});
  $('dashboard-layout-show-all').addEventListener('click',()=>{const next=M.clone(draft);next.cards.forEach(card=>card.visible=true);change(next);});
  $('dashboard-layout-reset').addEventListener('click',()=>change(M.theme()));
  $('dashboard-layout-save').addEventListener('click',()=>withBusy($('dashboard-layout-save'),async()=>{
    saving=true;$('dashboard-editor').inert=true;
    try{
      const result=await api('/api/dashboard/layout',{method:'PUT',body:M.normalize(draft)});saved=M.normalize(result);signature=JSON.stringify(saved);cache(saved);
      if(currentState)currentState.settings.dashboard=M.clone(saved);
      if(window.P1SConsole?.supportsStudioArrangement())window.P1SConsole.setLayoutMode('custom',{reapply:false});
      editing=false;draft=null;undo=[];redo=[];$('dashboard-layout-dialog').close();apply(saved);toast('Dashboard layout saved.');
    }finally{saving=false;$('dashboard-editor').inert=false;}
  }));
  $('dashboard-layout-export').addEventListener('click',()=>{
    const url=URL.createObjectURL(new Blob([JSON.stringify(M.normalize(draft),null,2)],{type:'application/json'})),link=document.createElement('a');link.href=url;link.download='p1s-dashboard-layout.json';link.hidden=true;document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  });
  $('dashboard-layout-import').addEventListener('click',()=>$('dashboard-layout-file').click());
  $('dashboard-layout-file').addEventListener('change',async event=>{
    try{const file=event.target.files[0];if(!file)return;if(file.size>65536)throw new Error('Choose a dashboard layout JSON file under 64 KB.');change(M.normalize(JSON.parse(await file.text())));toast('Layout imported as a preview. Save layout to keep it.');}
    catch(error){toast(error.message,true);}finally{event.target.value='';}
  });
  window.addEventListener('keydown',event=>{
    if(!editing)return;
    if(event.key==='Escape'&&gesture){endGesture(null,true);event.preventDefault();}
    const typing=event.target.matches('input,textarea,select');
    if(!typing&&(event.metaKey||event.ctrlKey)&&event.key.toLowerCase()==='z'){event.preventDefault();history(event.shiftKey?'redo':'undo');}
  });
  window.addEventListener('beforeunload',event=>{if(editing&&JSON.stringify(draft)!==JSON.stringify(saved)){event.preventDefault();event.returnValue='';}});
  function render(state){
    if(!state.settings.dashboard||editing)return;
    const next=M.present(state.settings.dashboard),key=JSON.stringify(next);if(key===signature)return;saved=next;signature=key;cache(saved);apply(saved);
  }
  try{const cached=localStorage.getItem(cacheKey);if(cached)saved=M.present(JSON.parse(cached));}catch{}
  apply(saved);window.P1SDashboard={render,reapply:()=>apply(editing?draft:saved)};if(typeof currentState!=='undefined'&&currentState)render(currentState);
})();

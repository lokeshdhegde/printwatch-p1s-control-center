'use strict';
// Presentation only: navigation and browser appearance, no API or printer access.
(function(){
  const el=id=>document.getElementById(id),jump=el('pw-jump-dialog'),input=el('pw-jump-input'),results=el('pw-jump-results');
  const A=window.P1SAppearance,reduced=matchMedia('(prefers-reduced-motion: reduce)').matches;
  let preferences=A.defaults(reduced),selected=0,visible=[];
  try{preferences=A.read(localStorage,reduced);}catch{}
  if(window.P1SInitialAppearance)preferences=A.normalize(window.P1SInitialAppearance,reduced);
  const appearanceControls=window.P1SAppearanceControls.mount(el('pw-appearance-choices'),patch=>{preferences=A.normalize({...preferences,...patch});save();});
  function apply(){
    A.apply(document.documentElement,preferences);appearanceControls.render(preferences);
    document.body.classList.toggle('pw-compact-nav',preferences.compactNav);document.body.classList.toggle('pw-reduce-motion',preferences.reduceMotion);
    el('pw-compact-nav').checked=preferences.compactNav;el('pw-reduce-motion').checked=preferences.reduceMotion;
    const color=document.querySelector('meta[name="theme-color"]');if(color)color.content=getComputedStyle(document.documentElement).getPropertyValue('--pw-bg').trim();
  }
  function save(){
    let saved=false;try{saved=A.write(localStorage,preferences);}catch{}
    apply();const status=el('pw-appearance-save-status');status.dataset.error=String(!saved);status.textContent=saved?'Appearance saved in this browser.':'Applied for now. Browser storage is unavailable, so these choices cannot be saved.';
  }
  const routes=[
    ['monitor','Printer overview','Dashboard, current print, model preview and live telemetry','layout-dashboard'],
    ['monitor','Live camera','P1S, external camera and monitoring','camera','camera-stage'],
    ['files','Files & storage','Import STL, 3MF or G-code, slice, send and print','folder-open'],
    ['cancel-recovery','Recover Print','Prepare a continuation from a saved cancelled print','refresh-cw'],
    ['print-history','Print History','Completed jobs, file links and Print again','scroll-text'],
    ['queue','Print queue','Prepared files and print jobs','list-ordered'],
    ['controls','Printer controls','Temperature, speed, movement, extrusion and fans','gamepad-2'],
    ['controls','Temperatures & speed','Nozzle, bed, cooling fans and speed profiles','thermometer','controls-temperature'],
    ['controls','Movement & extrusion','Homing, jog controls and extrusion','move','controls-motion'],
    ['controls','Load & unload filament','AMS material controls','layers-3','controls-ams'],
    ['ams','AMS & filament','Spools, humidity, filament and remaining material','layers-3'],
    ['printer','Device & calibration','Hardware, nozzle, firmware and calibration','printer'],
    ['errors','Errors & diagnostics','Bambu HMS codes, troubleshooting and notifications','circle-alert'],
    ['events','Activity & logs','Recent actions and monitoring events','scroll-text'],
    ['images','Image lab','Test a print photo for failures','image'],
    ['videos','Video lab','Analyze a video or test a stream','video'],
    ['learning','Learning','Review samples and train local detection models','graduation-cap'],
    ['chat','Gemini assistant','Printer reports and confirmed controls','activity'],
    ['network','Network','Printer connection and freshness','network'],
    ['developer','Developer tools','Reported data and telemetry','terminal'],
    ['settings','Settings','Saved printer, Cloud, camera and protection preferences','settings']
  ];
  function navigate(row){jump.close();if(row[4]&&typeof controllerNavigate==='function')controllerNavigate(row[0],row[4]);else location.hash='#'+row[0];}
  function render(){
    const query=input.value.trim().toLowerCase(),terms=query.split(/\s+/);
    visible=routes.filter(row=>terms.every(term=>row.join(' ').toLowerCase().includes(term)));
    const rank=row=>row[1].toLowerCase()===query?0:row[1].toLowerCase().startsWith(query)?1:terms.every(term=>row[1].toLowerCase().includes(term))?2:3;
    if(query)visible.sort((a,b)=>rank(a)-rank(b));selected=Math.max(0,Math.min(selected,visible.length-1));results.replaceChildren();
    if(!visible.length){const empty=document.createElement('p');empty.className='pw-jump-empty';empty.textContent='No matching pages. Try camera, filament, Cloud or errors.';results.appendChild(empty);}
    visible.forEach((row,index)=>{
      const a=document.createElement('a');a.href='#'+row[0];a.className='pw-jump-result';a.dataset.selected=String(index===selected);a.setAttribute('role','listitem');
      const icon=document.createElementNS('http://www.w3.org/2000/svg','svg'),use=document.createElementNS('http://www.w3.org/2000/svg','use');use.setAttribute('href','/static/controller-icons.svg#'+row[3]);icon.appendChild(use);a.appendChild(icon);
      const copy=document.createElement('span'),title=document.createElement('strong'),description=document.createElement('small');title.textContent=row[1];description.textContent=row[2];copy.append(title,description);a.appendChild(copy);
      const arrow=document.createElement('span');arrow.className='pw-jump-arrow';arrow.textContent='↗';a.appendChild(arrow);a.addEventListener('click',event=>{event.preventDefault();navigate(row);});results.appendChild(a);
    });
  }
  function openJump(){el('pw-appearance-dialog').close();selected=0;input.value='';render();if(!jump.open)jump.showModal();input.focus();}
  function closeNavigation(){document.body.classList.remove('pw-nav-open');el('pw-nav-toggle').setAttribute('aria-expanded','false');el('pw-nav-backdrop').hidden=true;}
  el('pw-quickfind').addEventListener('click',openJump);el('pw-jump-close').addEventListener('click',()=>jump.close());input.addEventListener('input',()=>{selected=0;render();});
  input.addEventListener('keydown',event=>{
    if(['ArrowDown','ArrowUp'].includes(event.key)){event.preventDefault();selected=Math.max(0,Math.min(visible.length-1,selected+(event.key==='ArrowDown'?1:-1)));render();results.children[selected]?.scrollIntoView({block:'nearest'});}
    if(event.key==='Enter'&&visible[selected]){event.preventDefault();navigate(visible[selected]);}
  });
  document.addEventListener('keydown',event=>{if((event.metaKey||event.ctrlKey)&&event.key.toLowerCase()==='k'){event.preventDefault();if(!document.querySelector('dialog[open]')||jump.open){jump.open?jump.close():openJump();}}if(event.key==='Escape')closeNavigation();});
  el('pw-appearance').addEventListener('click',()=>el('pw-appearance-dialog').showModal());el('pw-appearance-close').addEventListener('click',()=>el('pw-appearance-dialog').close());
  el('pw-compact-nav').addEventListener('change',event=>{preferences.compactNav=event.target.checked;save();});el('pw-reduce-motion').addEventListener('change',event=>{preferences.reduceMotion=event.target.checked;save();});
  el('pw-reset-appearance').addEventListener('click',()=>{preferences=A.defaults(reduced);save();});
  window.addEventListener('storage',event=>{if(event.key===A.key){try{preferences=A.normalize(JSON.parse(event.newValue||'{}'),reduced);apply();}catch{}}});
  el('pw-edit-dashboard').addEventListener('click',()=>{el('pw-appearance-dialog').close();location.hash='#monitor';requestAnimationFrame(()=>el('dashboard-customize').click());});
  el('pw-open-navigation').addEventListener('click',openJump);
  el('pw-nav-toggle').addEventListener('click',()=>{const open=document.body.classList.toggle('pw-nav-open');el('pw-nav-toggle').setAttribute('aria-expanded',String(open));el('pw-nav-backdrop').hidden=!open;});
  el('pw-nav-backdrop').addEventListener('click',closeNavigation);document.querySelectorAll('.sidebar a').forEach(a=>a.addEventListener('click',closeNavigation));window.addEventListener('hashchange',closeNavigation);
  [jump,el('pw-appearance-dialog')].forEach(dialog=>dialog.addEventListener('click',event=>{if(event.target!==dialog)return;const r=dialog.getBoundingClientRect();if(event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom)dialog.close();}));
  document.querySelectorAll('.sidebar .nav-link').forEach(link=>{if(!link.title)link.title=link.textContent.trim();});apply();
})();

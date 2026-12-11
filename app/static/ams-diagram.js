'use strict';

(function(){
  const svgNS='http://www.w3.org/2000/svg';
  const motionLabels={loading:'Loading',unloading:'Unloading',feeding:'Feeding'};
  const node=(tag,className,text)=>{
    const element=document.createElement(tag);
    if(className)element.className=className;
    if(text!==undefined)element.textContent=text;
    return element;
  };
  function setText(element,value){
    if(element.textContent!==value)element.textContent=value;
  }
  function setData(element,key,value){
    const next=String(value);
    if(element.dataset[key]!==next)element.dataset[key]=next;
  }
  function filamentColor(value){
    return /^#[a-f\d]{6}$/i.test(value||'')?value:'#777d86';
  }
  function slotAddress(unit,slot){
    return unit.id<80?unit.id*4+slot.slot-1:unit.id;
  }
  function externalMotion(ams,printerState){
    if(ams.motion==='loading'&&ams.target_tray===254)return 'loading';
    if(!ams.external_spool?.active)return 'idle';
    if(ams.motion==='unloading')return 'unloading';
    return ams.motion==='idle'&&printerState==='RUNNING'?'feeding':'idle';
  }
  function activity(ams,fresh,printerState){
    if(!fresh)return {label:'Last reported',motion:'idle',external:'idle'};
    const external=externalMotion(ams,printerState);
    for(const unit of ams.units||[]){
      const slot=unit.slots.find(item=>Object.hasOwn(motionLabels,item.motion));
      if(slot)return {label:motionLabels[slot.motion]+' · '+unit.name+' / A'+slot.slot,motion:slot.motion,external};
    }
    if(external!=='idle')return {label:motionLabels[external]+' · External spool',motion:external,external};
    return {label:ams.state==='Reading RFID'?'Reading RFID':'Filament path idle',motion:'idle',external};
  }

  function track(svg,points){
    const baseline=document.createElementNS(svgNS,'path');
    baseline.setAttribute('d',points);
    baseline.setAttribute('class','dc-route-base');
    baseline.setAttribute('vector-effect','non-scaling-stroke');
    const signal=baseline.cloneNode(false);
    signal.setAttribute('class','dc-route-signal');
    svg.append(baseline,signal);
    return signal;
  }
  function setTrack(path,motion,color){
    setData(path,'motion',motion);
    if(path.style.getPropertyValue('--dc-filament')!==color)path.style.setProperty('--dc-filament',color);
  }

  function mount(host,onSelect){
    let topology=null,tiles=[],trunk;
    function createTile(key,slotNumber){
      const external=key==='external';
      const card=node(external?'a':'button',external?'dc-external':'dc-cartridge');
      if(external)card.href='#ams';
      else{
        card.type='button';
        card.addEventListener('click',()=>onSelect(key));
      }
      const slotLabel=node('span','dc-cartridge-top',external?'EXT':'A'+slotNumber);
      const badge=node('i','dc-spool-badge');
      slotLabel.append(badge);
      const shell=node('span','dc-cartridge-body');
      const fill=node('i','dc-material-fill'),reel=node('span','dc-reel');
      reel.append(node('i','dc-reel-wheel'));
      reel.setAttribute('aria-hidden','true');
      const material=node('b','dc-spool-material');
      shell.append(fill,reel,material,node('span','dc-spool-core'));
      const weight=node('strong','dc-cartridge-weight');
      const estimate=node('small','dc-remaining-note');
      const name=node('small','dc-cartridge-name');
      card.append(slotLabel,shell,weight,estimate,name);
      return {card,badge,fill,material,weight,estimate,name};
    }
    function build(unit,slots,showExternal){
      tiles=unit?slots.map(slot=>createTile(slotAddress(unit,slot),slot.slot)):[];
      if(showExternal)tiles.push(createTile('external'));
      if(!tiles.length){
        host.replaceChildren(node('div','dc-empty','Waiting for AMS or external spool telemetry.'));
        return;
      }
      const cartridges=node('div','dc-cartridges');
      cartridges.style.setProperty('--dc-spool-columns',tiles.length);
      cartridges.append(...tiles.map(tile=>tile.card));
      const svg=document.createElementNS(svgNS,'svg');
      svg.setAttribute('viewBox','0 0 1000 64');
      svg.setAttribute('preserveAspectRatio','none');
      svg.setAttribute('class','dc-filament-paths');
      svg.setAttribute('aria-hidden','true');
      tiles.forEach((tile,index)=>{
        const x=(index+.5)*1000/tiles.length;
        tile.route=track(svg,`M${x} 0 C${x} 39 500 14 500 48`);
      });
      trunk=track(svg,'M500 48 V64');
      const foot=node('div','dc-diagram-foot');
      const terminal=node('span','dc-extruder-terminal','Extruder');
      foot.append(terminal,node('small','','Remaining amounts are printer estimates'));
      host.replaceChildren(cartridges,svg,foot);
    }
    function updateTile(tile,spool,motion,label,selected,isExternal){
      const present=!!(spool?.present||(isExternal&&spool?.active));
      const amount=window.P1SFilamentRemaining.describe(spool||{});
      const color=filamentColor(spool?.color);
      setData(tile.card,'active',!!spool?.active);
      setData(tile.card,'empty',!present);
      setData(tile.card,'motion',motion);
      if(tile.card.style.getPropertyValue('--dc-filament')!==color)tile.card.style.setProperty('--dc-filament',color);
      const badge=motionLabels[motion]||(spool?.active?'In use':'');
      setText(tile.badge,badge);
      tile.badge.hidden=!badge;
      tile.material.title=spool?.material||'';
      setText(tile.material,present?spool.material||'—':isExternal?'—':'Empty');
      setText(tile.weight,amount.label);
      tile.weight.title=amount.title;
      tile.weight.hidden=isExternal&&amount.gauge===null;
      setText(tile.estimate,present?amount.detail:'');
      tile.estimate.hidden=!present||(isExternal&&amount.gauge===null);
      setText(tile.name,isExternal?'External spool':spool?.name||'No spool');
      tile.fill.classList.toggle('unknown',amount.gauge===null);
      tile.fill.style.height=amount.gauge===null?'':Math.max(4,Math.min(100,amount.gauge))+'%';
      if(!isExternal){
        tile.card.disabled=!present||!selected.available;
        tile.card.setAttribute('aria-pressed',String(selected.current));
      }
      tile.card.setAttribute('aria-label',[label,present?spool.material||'Unknown material':'Empty',badge,
        tile.weight.hidden?'':amount.label,tile.estimate.hidden?'':amount.detail,
        isExternal?'View spool details':selected.available&&present?'Select spool':''].filter(Boolean).join('. '));
      setTrack(tile.route,motion,color);
      return color;
    }

    return {
      render(unit,external,fresh,externalState,selectedSlot){
        const slots=unit?.slots.slice(0,4)||[];
        const showExternal=!!(unit||external?.active||external?.present||external?.material||externalState!=='idle');
        const next=JSON.stringify([unit?.id,slots.map(slot=>slot.slot),showExternal]);
        if(next!==topology){
          topology=next;
          build(unit,slots,showExternal);
        }
        if(!tiles.length)return;
        let activeMotion='idle',activeColor='#777d86';
        slots.forEach((slot,index)=>{
          const motion=fresh&&Object.hasOwn(motionLabels,slot.motion)?slot.motion:'idle';
          const selected={available:unit.id<4,current:String(slotAddress(unit,slot))===String(selectedSlot)};
          const color=updateTile(tiles[index],slot,motion,unit.name+' / A'+slot.slot,selected,false);
          if(motion!=='idle'){activeMotion=motion;activeColor=color;}
        });
        if(showExternal){
          const color=updateTile(tiles.at(-1),external,externalState,'External spool',false,true);
          if(externalState!=='idle'){activeMotion=externalState;activeColor=color;}
        }
        setTrack(trunk,activeMotion,activeColor);
        setData(host,'motion',activeMotion);
      }
    };
  }
  window.P1SAMSView={mount,activity,slotAddress};
})();

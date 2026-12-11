'use strict';
// Pure layout operations, shared by the editor and its automated checks.
(function(root){
  const catalog=[
    ['print','Current print',6,340,4],['camera','Live camera',6,340,4],
    ['temp','Temperatures',5,236,4],['fan','Fans',3,236,3],['ams','AMS & filament',4,236,4],
    ['quick','Quick controls',4,286,4],['guard','Auto-pause',4,286,4],['signals','Failure signals',4,286,3],
    ['status','Device status',4,236,3],['bed','Bed clear check',4,236,3],['power','Power recovery',4,236,3],
    ['info','Print details',4,270,3],['ai','Detection statistics',4,270,3],['recent','Recent activity',4,270,4]
  ];
  const clone=value=>JSON.parse(JSON.stringify(value));
  const presets=[
    {id:'balanced',name:'Control room',description:'Full print preview, camera, telemetry and protection. All cards visible.'},
    {id:'camera',name:'Camera focus',description:'Large live view beside the current job, with detection and controls below.'},
    {id:'compact',name:'Essentials',description:'A compact arrangement of the eight most-used cards.'},
    {id:'desk',name:'Print desk',description:'Print and camera side by side, then temperatures, controls and material.'},
    {id:'watch',name:'Detection watch',description:'Camera and failure signals first, with protection and recovery close by.'},
    {id:'filament',name:'Filament bench',description:'A wide AMS view, material details, cooling and print information.'},
    {id:'diagnostics',name:'Diagnostics',description:'Device health, detection statistics, temperatures and recent activity.'},
    {id:'wall',name:'Wall display',description:'Large print and camera cards with just temperatures, AMS and auto-pause below.'},
    {id:'quiet',name:'Quiet desk',description:'A centered, minimal view of the print, camera, temperatures and protection.'}
  ];
  const defaults=()=>({version:1,density:'comfortable',canvas:'full',cards:catalog.map(([id,,span,height])=>({id,visible:true,span,height,title:''}))});
  function theme(){
    const layout=defaults(),order=['print','camera','temp','ams','guard','signals','quick','bed','power','status','fan','info','ai','recent'];
    layout.cards.sort((a,b)=>order.indexOf(a.id)-order.indexOf(b.id));
    layout.cards.forEach(card=>{
      card.span=['print','recent'].includes(card.id)?12:4;
      card.height=card.id==='print'?420:['camera','temp','ams'].includes(card.id)?315:
        ['guard','signals','quick'].includes(card.id)?320:['bed','power','status'].includes(card.id)?265:card.id==='recent'?300:270;
    });
    return layout;
  }
  // The selected Studio arrangement has its own presentation. Historical
  // custom geometry stays saved separately and is restored in Custom mode.
  function signal(){
    const layout=defaults(),order=['camera','print','temp','guard','recent','signals','status','bed','power','info','ai','fan','quick','ams'];
    layout.cards.sort((a,b)=>order.indexOf(a.id)-order.indexOf(b.id));
    layout.cards.forEach(card=>{card.visible=!['fan','quick','ams'].includes(card.id);card.span=4;card.height=280;});
    return layout;
  }
  // Present the untouched original standard layout in the new visual theme.
  // Any customized order, title, visibility, size or density is kept verbatim.
  function present(value){const layout=normalize(value);return JSON.stringify(layout)===JSON.stringify(defaults())?theme():layout;}
  const allowed=(value,keys)=>Object.keys(value).every(key=>keys.includes(key));
  function normalize(value){
    if(!value||typeof value!=='object'||Array.isArray(value)||!allowed(value,['version','density','canvas','cards'])||value.version!==1)throw new Error('Choose a P1S dashboard layout file (version 1).');
    if(!['comfortable','compact'].includes(value.density)||!['full','contained'].includes(value.canvas)||!Array.isArray(value.cards)||value.cards.length>24)throw new Error('This dashboard layout has invalid options.');
    const seen=new Set();const cards=value.cards.map(card=>{
      const definition=catalog.find(row=>row[0]===card?.id);
      if(!definition||seen.has(card.id)||!allowed(card,['id','visible','span','height','title']))throw new Error('The layout contains unknown or duplicate cards.');
      seen.add(card.id);
      if(typeof card.visible!=='boolean'||!Number.isInteger(card.span)||card.span<definition[4]||card.span>12||
         (card.height!==null&&(!Number.isInteger(card.height)||card.height<180||card.height>900))||typeof card.title!=='string'||card.title.length>60||/[\x00-\x1f]/.test(card.title))throw new Error('A card has an invalid title, width or height.');
      return {id:card.id,visible:card.visible,span:card.span,height:card.height,title:card.title.trim()};
    });
    cards.push(...defaults().cards.filter(card=>!seen.has(card.id)));
    return {version:1,density:value.density,canvas:value.canvas,cards};
  }
  function move(layout,id,targetIndex){
    const next=clone(layout),index=next.cards.findIndex(card=>card.id===id);
    if(index<0)return next;
    const [card]=next.cards.splice(index,1);next.cards.splice(Math.max(0,Math.min(next.cards.length,targetIndex)),0,card);return next;
  }
  function preset(name){
    if(name==='balanced')return theme();
    const layout=defaults();
    if(name==='camera'){
      const order=['camera','print','signals','guard','quick','temp','ams','fan','bed','power','status','info','ai','recent'];
      layout.cards.sort((a,b)=>order.indexOf(a.id)-order.indexOf(b.id));
      layout.cards.forEach(card=>{
        if(['camera','print'].includes(card.id)){card.span=card.id==='camera'?8:4;card.height=420;}
        if(['info','ai','recent'].includes(card.id))card.visible=false;
        if(card.id==='temp')card.span=4;
        if(card.id==='fan')card.span=4;
      });
    }else if(name==='compact'){
      layout.density='compact';
      const visible=['print','camera','temp','ams','guard','signals','quick','status'];
      layout.cards.forEach(card=>{card.visible=visible.includes(card.id);card.height=['print','camera'].includes(card.id)?300:240;if(!['print','camera'].includes(card.id))card.span=4;});
    }else{
      // Rows define only the presentation. Hidden cards continue operating.
      const specs={
        desk:{rows:[[['print',6],['camera',6],440],[['temp',4],['quick',4],['ams',4],315],[['guard',4],['bed',4],['power',4],320],[['status',4],['fan',4],['info',4],290]]},
        watch:{rows:[[['camera',8],['signals',4],470],[['print',8],['guard',4],440],[['temp',4],['bed',4],['power',4],310],[['status',4],['quick',4],['ams',4],315]]},
        filament:{rows:[[['ams',8],['print',4],460],[['camera',6],['temp',6],350],[['fan',4],['quick',4],['info',4],300],[['guard',4],['status',4],['recent',4],320]]},
        diagnostics:{rows:[[['status',4],['signals',4],['ai',4],340],[['temp',8],['fan',4],300],[['camera',6],['print',6],440],[['recent',8],['quick',4],340],[['guard',4],['bed',4],['power',4],320]]},
        wall:{rows:[[['print',6],['camera',6],540],[['temp',4],['ams',4],['guard',4],350]]},
        quiet:{canvas:'contained',rows:[[['print',12],420],[['camera',8],['temp',4],350],[['guard',4],['bed',4],['power',4],315]]}
      };
      const spec=specs[name];
      if(spec){
        const order=[];layout.cards.forEach(card=>card.visible=false);
        for(const row of spec.rows){
          const height=row[row.length-1];
          for(const [id,span] of row.slice(0,-1)){
            const card=layout.cards.find(card=>card.id===id);Object.assign(card,{span,height,visible:true});order.push(id);
          }
        }
        layout.cards.sort((a,b)=>(order.includes(a.id)?order.indexOf(a.id):99)-(order.includes(b.id)?order.indexOf(b.id):99));
        if(spec.canvas)layout.canvas=spec.canvas;
      }
    }
    return layout;
  }
  const model={catalog,defaults,normalize,move,preset,clone,theme,signal,present,presets};
  if(typeof module==='object'&&module.exports)module.exports=model;
  else root.P1SDashboardModel=model;
})(globalThis);

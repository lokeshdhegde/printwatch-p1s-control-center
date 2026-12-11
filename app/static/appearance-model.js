'use strict';
// Browser display preferences only. No printer settings or credentials belong here.
(function(root){
  const key='printwatch.appearance.v1';
  const themes=[
    {id:'signal',name:'Carbon Signal',description:'Matte black · amber · Studio device workspace'},
    {id:'glass',name:'Liquid Glass',description:'Smoked glass · cool silver · Studio device workspace'},
    {id:'ink',name:'Ink',description:'True black · brushed silver'},
    {id:'carbon',name:'Carbon',description:'Warm charcoal · clay'},
    {id:'graphite',name:'Graphite',description:'Soft grey · chalk'},
    {id:'slate',name:'Slate',description:'Cool charcoal · ice blue'},
    {id:'olive',name:'Olive',description:'Earth grey · muted green'},
    {id:'console',name:'Device Console',description:'Black · amber · camera, motion & AMS layout'}
  ];
  const fonts=[
    {id:'studio',name:'Studio',description:'Manrope / IBM Plex Sans'},
    {id:'technical',name:'Technical',description:'IBM Plex Sans'},
    {id:'geometric',name:'Geometric',description:'Space Grotesk / IBM Plex Sans'},
    {id:'system',name:'Native',description:'Your system typeface'}
  ];
  function defaults(reduceMotion=false){return {theme:'signal',font:'studio',compactNav:false,reduceMotion:!!reduceMotion};}
  function normalize(value,reduceMotion=false){
    const next=defaults(reduceMotion);
    if(!value||typeof value!=='object'||Array.isArray(value))return next;
    if(themes.some(theme=>theme.id===value.theme))next.theme=value.theme;
    if(fonts.some(font=>font.id===value.font))next.font=value.font;
    for(const name of ['compactNav','reduceMotion'])if(typeof value[name]==='boolean')next[name]=value[name];
    return next;
  }
  function read(storage,reduceMotion=false){try{return normalize(JSON.parse(storage.getItem(key)||'{}'),reduceMotion);}catch{return defaults(reduceMotion);}}
  function write(storage,value){const next=normalize(value);try{storage.setItem(key,JSON.stringify(next));return true;}catch{return false;}}
  function apply(element,value){const next=normalize(value);element.dataset.theme=next.theme;element.dataset.font=next.font;return next;}
  const model={key,themes,fonts,defaults,normalize,read,write,apply};
  if(typeof module==='object'&&module.exports)module.exports=model;else root.P1SAppearance=model;
})(globalThis);

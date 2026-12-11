'use strict';
// Runs before stylesheets to restore the chosen palette without a theme flash.
(function(){
  const M=window.P1SAppearance,reduced=matchMedia('(prefers-reduced-motion: reduce)').matches;
  let value=M.defaults(reduced);try{value=M.read(localStorage,reduced);}catch{}
  const params=new URLSearchParams(location.search),theme=params.get('theme');
  // The selected design is installed once. Subsequent user theme choices win.
  const release='printwatch.design.carbon-signal.20261110.arrangement2';
  try{if(localStorage.getItem(release)!=='1'){if(!M.themes.some(item=>item.id===theme))value.theme='signal';if(M.write(localStorage,value))localStorage.setItem(release,'1');}}catch{}
  if(M.themes.some(item=>item.id===theme)){
    value.theme=theme;try{M.write(localStorage,value);}catch{}
    params.delete('theme');const query=params.toString();history.replaceState(history.state,'',location.pathname+(query?'?'+query:'')+location.hash);
  }
  window.P1SInitialAppearance=value;
  M.apply(document.documentElement,value);
})();

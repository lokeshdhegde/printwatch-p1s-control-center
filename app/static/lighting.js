'use strict';
(function(){
  const toggle=document.getElementById('lighting-enabled'),status=document.getElementById('lighting-status'),saved=document.getElementById('lighting-save-status');
  let saving=false;
  function render(state){
    const config=state.settings.lighting,light=state.automatic_light;if(!config||!light)return;
    if(!saving)toggle.checked=config.enabled;
    status.textContent=light.message;
    const labels={off:'OFF',on:'LIGHT ON',waiting:'WAITING',requesting:'TURNING ON',confirming:'VERIFYING',attention:'CHECK LIGHT'};
    setBadge('#lighting-badge',labels[light.phase]||'WAITING',light.phase==='on'?'good':light.phase==='attention'?'warning':'');
  }
  toggle.addEventListener('change',async()=>{
    if(saving)return;saving=true;toggle.disabled=true;const enabled=toggle.checked;saved.textContent='Saving…';
    try{
      const result=await api('/api/lighting/settings',{method:'PUT',body:{enabled}});
      if(currentState){currentState.settings.lighting=result.settings;currentState.automatic_light=result.status;}
      saved.textContent='Saved. This preference stays on this machine until you change it.';
    }catch(error){if(currentState?.settings.lighting)toggle.checked=currentState.settings.lighting.enabled;saved.textContent='Could not save: '+error.message;toast(error.message,true);}
    finally{saving=false;toggle.disabled=false;if(currentState)render(currentState);}
  });
  window.P1SLighting={render};if(typeof currentState!=='undefined'&&currentState)render(currentState);
})();

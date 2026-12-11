'use strict';
// Shared presentation for AMS estimates. Spool presence never follows a weight.
(function(root){
  function describe(slot={}){
    const percent=Number.isFinite(slot.remaining_percent)&&slot.remaining_percent>=0&&slot.remaining_percent<=100?slot.remaining_percent:null;
    const grams=Number.isFinite(slot.remaining_g)?slot.remaining_g:null;
    const status=slot.remaining_status;
    const raw=percent===null?'':`${percent}% reported estimate`;
    if(!slot.present)return {label:'—',detail:'No spool detected',title:'No spool detected',gauge:null,uncertain:false};
    if(grams!==null&&grams>0){
      const estimated=slot.remaining_g_source!=='reported';
      const value=grams<0.01?'<0.01':String(Math.round(grams*100)/100);
      const title=estimated?'Estimated from the printer’s remaining percentage and original net filament mass. This is not a measured weight.':'Positive remaining grams reported by the printer.';
      return {label:`${estimated?'~':''}${value} g`,detail:raw||'Percentage unavailable',title,gauge:percent>0?percent:null,uncertain:false};
    }
    const gated=['disabled','unsupported','unknown','invalid'].includes(status);
    if(!gated&&(percent===0||grams===0||['zero_estimate','reported_zero'].includes(status))){
      const detail=grams===0&&slot.remaining_g_source==='reported'?'0 g reported · unverified':raw||'Zero weight reported · unverified';
      return {label:'Unverified',detail,title:slot.remaining_note||'The printer reports a zero estimate. Remaining grams are unavailable; this does not establish that the spool is empty.',gauge:null,uncertain:true};
    }
    if(!gated&&percent!==null&&percent>0)return {label:`~${percent}%`,detail:'Weight unavailable',title:slot.remaining_note||'Only an approximate remaining percentage is available; no gram weight can be established.',gauge:percent,uncertain:true};
    return {label:'Unavailable',detail:status==='disabled'?'Estimation disabled':status==='unsupported'?'No RFID estimate':'Weight not reported',title:slot.remaining_note||'No valid remaining weight is available. Filament presence is reported separately.',gauge:null,uncertain:true};
  }
  const api={describe};if(typeof module==='object'&&module.exports)module.exports=api;else root.P1SFilamentRemaining=api;
})(globalThis);

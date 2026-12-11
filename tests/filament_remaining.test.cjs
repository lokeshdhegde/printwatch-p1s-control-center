const {test}=require('node:test');
const assert=require('node:assert/strict');
const {describe}=require('../app/static/filament-remaining.js');

test('active black spool with the old server zero estimate is unverified, not empty',()=>{
 const r=describe({present:true,active:true,color:'#000000',remaining_percent:0,remaining_g:0,remaining_g_source:'estimated'});
 assert.equal(r.label,'Unverified');assert.equal(r.gauge,null);assert.match(r.detail,/0% reported estimate/);assert.doesNotMatch(r.label,/0 g|empty/i);
});
test('normalized unavailable zero does not invent a positive remaining mass',()=>{
 const r=describe({present:true,remaining_percent:0,remaining_g:null,remaining_status:'zero_estimate'});
 assert.equal(r.label,'Unverified');assert.equal(r.gauge,null);assert.doesNotMatch(r.detail,/<1%|less than/i);
});
test('nonzero estimates and explicit positive grams keep their source labels',()=>{
 assert.equal(describe({present:true,remaining_percent:19,remaining_g:190,remaining_g_source:'estimated'}).label,'~190 g');
 const explicit=describe({present:true,remaining_percent:0,remaining_g:207,remaining_g_source:'reported'});
 assert.equal(explicit.label,'207 g');assert.equal(explicit.gauge,null);
});
test('zero reported grams and rounded zero estimates cannot imply empty',()=>{
 for(const slot of [
  {remaining_percent:69,remaining_g:0,remaining_g_source:'reported'},
  {remaining_percent:0.01,remaining_g:0,remaining_g_source:'estimated'}
 ]){const r=describe({present:true,...slot});assert.equal(r.label,'Unverified');assert.equal(r.gauge,null);}
});
test('disabled or unsupported estimation does not display stale mass or an empty gauge',()=>{
 for(const status of ['disabled','unsupported','unknown','invalid']){
  const r=describe({present:true,remaining_percent:0,remaining_g:null,remaining_status:status});assert.equal(r.label,'Unavailable');assert.equal(r.gauge,null);
 }
});
test('only presence determines an empty slot',()=>{
 const r=describe({present:false,remaining_percent:0,remaining_g:0});assert.equal(r.label,'—');assert.equal(r.detail,'No spool detected');
});
test('a small positive report stays positive when formatted',()=>{
 assert.equal(describe({present:true,remaining_g:0.4,remaining_g_source:'reported'}).label,'0.4 g');
 assert.equal(describe({present:true,remaining_g:0.001,remaining_g_source:'reported'}).label,'<0.01 g');
});

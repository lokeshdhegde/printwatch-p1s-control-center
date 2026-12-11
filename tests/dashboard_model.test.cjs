const {test}=require('node:test');
const assert=require('node:assert/strict');
const M=require('../app/static/dashboard-model.js');

test('all presets are complete, valid layouts with each card once',()=>{
  for(const {id:name} of M.presets){
    const layout=M.normalize(M.preset(name));
    assert.equal(layout.cards.length,14);
    assert.equal(new Set(layout.cards.map(card=>card.id)).size,14);
  }
});
test('specialized presets fill complete rows and preserve independent card settings',()=>{
  for(const {id} of M.presets.filter(preset=>!['camera','compact'].includes(preset.id))){
    let columns=0;
    for(const card of M.preset(id).cards.filter(card=>card.visible)){
      columns+=card.span;assert.ok(columns<=12,`${id}: card overflows its row`);
      if(columns===12)columns=0;
    }
    assert.equal(columns,0,`${id}: incomplete final row`);
  }
  const first=M.preset('filament');first.cards[0].title='My AMS';first.cards[0].visible=false;
  assert.equal(M.preset('filament').cards[0].title,'');assert.equal(M.preset('filament').cards[0].visible,true);
  assert.equal(M.preset('quiet').canvas,'contained');
});
test('default widths fill consecutive rows without an oversized stacked cell',()=>{
  const rows=[];let sum=0;
  for(const card of M.defaults().cards){sum+=card.span;if(sum===12){rows.push(sum);sum=0;}assert.ok(sum<12);}
  assert.deepEqual(rows,[12,12,12,12,12]);assert.equal(sum,0);
});
test('moving a hidden card preserves settings and does not mutate saved layout',()=>{
  const original=M.defaults();original.cards[1].visible=false;original.cards[1].title='My camera';original.cards[1].height=500;
  const next=M.move(original,'camera',0);
  assert.equal(original.cards[0].id,'print');assert.equal(next.cards[0].id,'camera');
  assert.equal(next.cards[0].visible,false);assert.equal(next.cards[0].title,'My camera');assert.equal(next.cards[0].height,500);
  assert.deepEqual(M.normalize(JSON.parse(JSON.stringify(next))),next);
});
test('import appends new cards while retaining user order and explicit hidden cards',()=>{
  const layout=M.defaults();layout.cards=[{id:'camera',visible:false,span:12,height:null,title:'Camera first'}];
  const next=M.normalize(layout);assert.equal(next.cards[0].id,'camera');assert.equal(next.cards[0].visible,false);assert.equal(next.cards.length,14);
});
test('rejects personal configuration, invalid dimensions and duplicate widget injection',()=>{
  assert.throws(()=>M.normalize({...M.defaults(),api_key:'secret'}));
  const layout=M.defaults();layout.cards[0].span=1;assert.throws(()=>M.normalize(layout));
  const duplicate=M.defaults();duplicate.cards.push(duplicate.cards[0]);assert.throws(()=>M.normalize(duplicate));
  const unknown=M.defaults();unknown.cards[0].id='other-api';assert.throws(()=>M.normalize(unknown));
});
test('any card can be hidden and custom single-line titles roundtrip as data',()=>{
  const layout=M.defaults();layout.cards.forEach(card=>card.visible=false);layout.cards[0].title='<b>My print</b>';
  assert.equal(M.normalize(layout).cards.filter(card=>card.visible).length,0);
  assert.equal(M.normalize(layout).cards[0].title,'<b>My print</b>');
});
test('the new theme presents the original standard layout without mutating its data',()=>{
  const saved=M.defaults(),before=JSON.stringify(saved),presented=M.present(saved);
  assert.equal(presented.cards[0].id,'print');assert.equal(presented.cards[0].span,12);
  assert.equal(JSON.stringify(saved),before);assert.equal(presented.cards.length,14);
  assert.deepEqual(M.normalize(presented),presented);
});
test('existing custom layouts, hidden cards and titles remain unchanged by the theme',()=>{
  const saved=M.defaults();saved.cards[0].title='My print';saved.cards[2].visible=false;saved.density='compact';
  assert.deepEqual(M.present(saved),saved);
  assert.deepEqual(M.present(M.preset('camera')),M.preset('camera'));
});
test('Studio arrangement is independent of historical card geometry',()=>{
  const custom=M.preset('filament'),before=JSON.stringify(custom),studio=M.normalize(M.signal());
  assert.deepEqual(studio.cards.slice(0,5).map(card=>card.id),['camera','print','temp','guard','recent']);
  assert.ok(studio.cards.slice(0,5).every(card=>card.visible));
  assert.deepEqual(studio.cards.filter(card=>!card.visible).map(card=>card.id),['fan','quick','ams']);
  assert.ok(studio.cards.slice(5).filter(card=>card.visible).every(card=>card.span===4));
  assert.equal(JSON.stringify(custom),before);
});

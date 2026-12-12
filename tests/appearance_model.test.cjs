const {test}=require('node:test');
const assert=require('node:assert/strict');
const A=require('../app/static/appearance-model.js');

test('previous display preferences survive while new theme and fonts get defaults',()=>{
  const previous={compactNav:true,reduceMotion:false};
  assert.deepEqual(A.normalize(previous,true),{theme:'signal',font:'studio',compactNav:true,reduceMotion:false});
  assert.equal(A.normalize({},true).reduceMotion,true);
});
test('unknown values and private settings cannot enter the display store',()=>{
  const input={theme:'url(evil)',font:'<script>',compactNav:'true',reduceMotion:0,api_key:'private',access_code:'private'};
  const writes=[],storage={setItem:(key,value)=>writes.push([key,JSON.parse(value)])};
  assert.equal(A.write(storage,input),true);
  assert.deepEqual(writes,[[A.key,A.defaults()]]);
  assert.deepEqual(A.normalize(['ink']),A.defaults());
});
test('saved choices roundtrip and corrupt or unavailable storage fails gracefully',()=>{
  let stored='';const storage={setItem:(key,value)=>{stored=value;},getItem:()=>stored};
  const choice={theme:'glass',font:'technical',compactNav:true,reduceMotion:true};
  assert.equal(A.write(storage,choice),true);assert.deepEqual(A.read(storage),choice);
  storage.getItem=()=>'{bad json';assert.deepEqual(A.read(storage,true),A.defaults(true));
  const blocked={getItem:()=>{throw new Error('blocked');},setItem:()=>{throw new Error('blocked');}};
  assert.deepEqual(A.read(blocked),A.defaults());assert.equal(A.write(blocked,choice),false);
});

test('only the first three palettes remain and saved layouts keep display options',()=>{
  assert.deepEqual(A.themes.map(t=>t.id),['signal','glass','ink']);
  for(const theme of ['carbon','graphite','slate','olive','console']){
    assert.deepEqual(A.normalize({theme,font:'technical',compactNav:true,reduceMotion:true}),
      {theme:'signal',font:'technical',compactNav:true,reduceMotion:true});
  }
});

import * as THREE from './vendor/three/build/three.module.min.js';
import { OrbitControls } from './vendor/three/examples/jsm/controls/OrbitControls.js';
import { STLLoader } from './vendor/three/examples/jsm/loaders/STLLoader.js';
import { OBJLoader } from './vendor/three/examples/jsm/loaders/OBJLoader.js';
import { ThreeMFLoader } from './vendor/three/examples/jsm/loaders/3MFLoader.js';
import { PreviewSource, PreviewArchive, PreviewError } from './preview-archive.js?v=preview2';

const el=id=>document.getElementById(id);
const supported=file=>['3mf','stl','obj','gcode'].includes(file.kind);
const maxBytes=64*1024*1024;
let library=[],libraryPromise=null,libraryReady=false,librarySignature='';
let latestState=null,followJob=true,jobKey='',loadedKey='',generation=0,aborter=null;
let source=null,archive=null,record=null,thumbnailURL=null,model=null,grid=null,modelName='',triangles=0,viewMode='empty';
let renderer=null,scene=null,camera=null,controls=null,renderFrame=0,modelSize=null,graphicsUnavailable=false;
let wireframe=false;
const surface=el('model-preview-surface'),home=el('model-preview-home'),dialog=el('model-preview-dialog');

function text(id,value){const node=el(id);if(node&&node.textContent!==String(value))node.textContent=String(value);}
function notify(message,error=false){if(typeof toast==='function')toast(message,error);}
function status(message,busy=false){
  text('preview-status',message);text('preview-tile-caption',message);
  surface.setAttribute('aria-busy',String(busy));el('preview-loading').hidden=!busy;
}
function describe(){
  const auto=followJob && record;
  text('preview-source',auto?'Linked print file':record?'Library file':'Local model');
  text('preview-filename',modelName||'Choose a model or sliced file');
  text('preview-title',modelName||'Model & print preview');
  el('preview-follow-job').disabled=followJob;
}
function disposeObject(object){
  const geometries=new Set(),materials=new Set(),textures=new Set();
  object?.traverse(child=>{if(child.geometry)geometries.add(child.geometry);for(const material of Array.isArray(child.material)?child.material:[child.material])if(material){materials.add(material);for(const value of Object.values(material))if(value?.isTexture)textures.add(value);}});
  geometries.forEach(g=>g.dispose());materials.forEach(m=>m.dispose());textures.forEach(t=>t.dispose());
}
function clearModel(){
  wireframe=false;
  if(el('preview-wireframe')){el('preview-wireframe').disabled=true;el('preview-wireframe').setAttribute('aria-pressed','false');}
  if(el('preview-reset-home'))el('preview-reset-home').disabled=true;
  if(model){scene?.remove(model);disposeObject(model);model=null;}
  if(grid){scene?.remove(grid);grid.geometry.dispose();grid.material.dispose();grid=null;}
  modelSize=null;triangles=0;
  if(thumbnailURL){URL.revokeObjectURL(thumbnailURL);thumbnailURL=null;}
  el('model-preview-thumbnail').removeAttribute('src');
  el('preview-model-mode').disabled=true;el('preview-image-mode').disabled=true;
  el('preview-views').hidden=true;
}
function setMode(mode){
  viewMode=mode;
  if(renderer)renderer.domElement.hidden=mode!=='model';
  el('model-preview-thumbnail').hidden=mode!=='image';
  el('preview-empty').hidden=mode!=='empty';
  el('preview-model-mode').classList.toggle('active',mode==='model');
  el('preview-image-mode').classList.toggle('active',mode==='image');
  el('preview-model-mode').setAttribute('aria-pressed',String(mode==='model'));
  el('preview-image-mode').setAttribute('aria-pressed',String(mode==='image'));
  el('preview-views').hidden=mode!=='model';
  if(controls)controls.enabled=mode==='model';
  if(el('preview-wireframe'))el('preview-wireframe').disabled=mode!=='model'||!model;
  if(el('preview-reset-home'))el('preview-reset-home').disabled=mode!=='model'||!model;
  if(mode==='model')resize();
}
function requestRender(){
  if(renderFrame || !renderer || viewMode!=='model')return;
  renderFrame=requestAnimationFrame(()=>{renderFrame=0;if(surface.getBoundingClientRect().width>5 && viewMode==='model')renderer.render(scene,camera);});
}
function initializeRenderer(){
  if(renderer)return;
  if(graphicsUnavailable)throw new PreviewError('3D graphics are unavailable in this browser. Use the slicer image or open this page in Safari/Chrome.');
  try{renderer=new THREE.WebGLRenderer({antialias:true,alpha:true,powerPreference:'low-power'});}
  catch{graphicsUnavailable=true;throw new PreviewError('3D graphics are unavailable in this browser. The slicer image can still be displayed.');}
  renderer.setPixelRatio(Math.min(window.devicePixelRatio||1,1.75));
  renderer.setClearColor(0,0);renderer.outputColorSpace=THREE.SRGBColorSpace;
  renderer.domElement.setAttribute('aria-label','Interactive model preview. Drag to rotate; scroll to zoom.');
  surface.prepend(renderer.domElement);
  scene=new THREE.Scene();camera=new THREE.PerspectiveCamera(35,1,.01,100000);
  scene.add(new THREE.HemisphereLight(0xe4d4ff,0x30263e,2.5));
  const key=new THREE.DirectionalLight(0xffffff,3.2);key.position.set(2,4,3);scene.add(key);
  const fill=new THREE.DirectionalLight(0xc3d5cf,1.8);fill.position.set(-3,1,-2);scene.add(fill);
  controls=new OrbitControls(camera,renderer.domElement);controls.enableDamping=false;controls.screenSpacePanning=true;controls.addEventListener('change',requestRender);
  renderer.domElement.addEventListener('webglcontextlost',event=>{event.preventDefault();graphicsUnavailable=true;setMode(thumbnailURL?'image':'empty');status('3D graphics were interrupted. Reload this page to restore the model view.');});
}
function resize(){
  if(!renderer||viewMode!=='model')return;
  const {width,height}=surface.getBoundingClientRect();if(width<5||height<5)return;
  renderer.setSize(width,height,false);camera.aspect=width/height;camera.updateProjectionMatrix();requestRender();
}
function resetView(direction='isometric'){
  if(!model||!modelSize||!renderer)return;
  const {width,height}=surface.getBoundingClientRect();camera.aspect=Math.max(.2,width/Math.max(height,1));
  const fov=THREE.MathUtils.degToRad(camera.fov),horizontal=2*Math.atan(Math.tan(fov/2)*camera.aspect);
  const distance=Math.max(modelSize.length()/2,.1)/Math.sin(Math.min(fov,horizontal)/2)*1.2;
  camera.near=Math.max(distance/2000,.0001);camera.far=distance*100;camera.up.set(0,1,0);
  const vector=direction==='front'?new THREE.Vector3(0,.08,1):direction==='top'?new THREE.Vector3(0,1,.001):new THREE.Vector3(1,.75,1);
  camera.position.copy(vector.normalize().multiplyScalar(distance));controls.target.set(0,0,0);controls.minDistance=distance/30;controls.maxDistance=distance*10;camera.updateProjectionMatrix();controls.update();resize();
}
function installModel(object,kind,unit){
  initializeRenderer();
  let count=0;
  object.traverse(child=>{
    if(!child.isMesh)return;
    const position=child.geometry.getAttribute('position');
    if(!position||!position.array.every(Number.isFinite))throw new PreviewError('The model contains invalid coordinates.');
    count+=(child.geometry.index?.count||position.count)/3;
    if(!child.geometry.getAttribute('normal'))child.geometry.computeVertexNormals();
    if(kind!=='3mf'){
      const previous=child.material;
      child.material=new THREE.MeshStandardMaterial({color:child.geometry.getAttribute('color')?0xffffff:0xe28c69,roughness:.61,metalness:.045,side:THREE.DoubleSide,vertexColors:!!child.geometry.getAttribute('color')});
      for(const material of Array.isArray(previous)?previous:[previous])material?.dispose();
    }
  });
  if(!count || count>1200000)throw new PreviewError(!count?'This sliced file contains no 3D mesh. Its plate image is available instead.':'This model is too detailed for interactive preview.');
  object.rotation.x=-Math.PI/2;object.updateMatrixWorld(true);
  const bounds=new THREE.Box3().setFromObject(object),size=bounds.getSize(new THREE.Vector3()),center=bounds.getCenter(new THREE.Vector3());
  if(bounds.isEmpty()||![size.x,size.y,size.z].every(Number.isFinite)||size.length()===0)throw new PreviewError('No visible 3D geometry was found.');
  object.position.sub(center);model=object;modelSize=size;triangles=Math.round(count);scene.add(object);
  const span=Math.max(size.x,size.z,size.y,.1)*1.7;
  grid=new THREE.GridHelper(span,12,0x53635a,0x303a34);grid.position.y=-size.y/2-.001*span;grid.material.transparent=true;grid.material.opacity=.42;scene.add(grid);
  el('preview-model-mode').disabled=false;
  text('preview-geometry-info',`${triangles.toLocaleString()} triangles · ${size.x.toFixed(1)} × ${size.z.toFixed(1)} × ${size.y.toFixed(1)} ${unit==='millimeter'?'mm':unit==='unspecified'?'file units':unit}`);
  setMode('model');resetView();
}
async function setThumbnail(blob,token){
  if(token!==generation)return;
  if(thumbnailURL)URL.revokeObjectURL(thumbnailURL);
  thumbnailURL=URL.createObjectURL(blob);el('model-preview-thumbnail').src=thumbnailURL;
  el('preview-image-mode').disabled=false;
  if(viewMode!=='model')setMode('image');
}
async function selectPlate(number,token=generation){
  if(!archive)return;
  const chosen=archive;const blob=await chosen.thumbnail(number);
  if(token!==generation)return;
  if(blob)await setThumbnail(blob,token);
  if(viewMode==='image')status(`Slicer preview · Plate ${number}`);
}
function updatePlates(){
  const choices=archive?.plates()||[];
  el('preview-plate').replaceChildren(...choices.map(number=>new Option(`Plate ${number}`,String(number))));
  el('preview-plate-field').hidden=!choices.length;
}
async function load(sourceValue,sourceRecord=null,asJob=false){
  const token=++generation;aborter?.abort();aborter=new AbortController();
  source=sourceValue;record=sourceRecord;followJob=asJob;modelName=sourceValue.name;
  if(sourceRecord)source=PreviewSource.library(sourceRecord,aborter.signal);
  archive=null;clearModel();setMode('empty');describe();updatePlates();
  text('preview-empty-title','Loading print preview…');text('preview-empty-help','Reading the selected file locally.');status('Loading preview…',true);
  text('preview-geometry-info','');
  try{
    const kind=(sourceRecord?.kind||source.name.split('.').pop()).toLowerCase();
    if(kind==='3mf'){
      const nextArchive=await new PreviewArchive(source).open();if(token!==generation)return;archive=nextArchive;
      updatePlates();
      const currentPlate=asJob?String(latestState?.printer?.telemetry?.reported?.gcode_file||'').match(/plate_(\d+)\.gcode/i)?.[1]:null;
      if(currentPlate&&archive.plates().includes(Number(currentPlate)))el('preview-plate').value=currentPlate;
      const plate=Number(el('preview-plate').value)||1;
      try{await selectPlate(plate,token);}catch(error){if(!(error instanceof PreviewError))throw error;}
      if(token!==generation)return;
      const packageData=await archive.geometryPackage();if(token!==generation)return;
      if(packageData){
        const object=new ThreeMFLoader().parse(packageData.bytes.buffer);
        try{installModel(object,'3mf',packageData.unit);}catch(error){disposeObject(object);throw error;}
      }
      if(model)status('Project geometry · drag to rotate, scroll to zoom');
      else if(thumbnailURL){setMode('image');status(`Slicer preview · Plate ${plate} · this sliced file has no 3D mesh`);}
      else throw new PreviewError('This 3MF has no plate image or model mesh. Open the original STL or project 3MF.');
    }else if(kind==='stl'||kind==='obj'){
      if(source.size>maxBytes)throw new PreviewError('Choose a model under 64 MB for interactive 3D preview.');
      const bytes=await source.range(0,source.size);if(token!==generation)return;
      let object;
      if(kind==='stl'){
        const geometry=new STLLoader().parse(bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.byteLength));
        object=new THREE.Mesh(geometry,new THREE.MeshStandardMaterial());
      }else object=new OBJLoader().parse(new TextDecoder().decode(bytes));
      try{installModel(object,kind,'unspecified');}catch(error){disposeObject(object);throw error;}
      status('Model geometry · drag to rotate, scroll to zoom');
    }else if(kind==='gcode'){
      const header=new TextDecoder().decode(await source.range(0,Math.min(source.size,1024*1024)));
      const match=header.match(/;\s*thumbnail(?:_PNG)? begin[^\r\n]*[\r\n]+([\s\S]*?);\s*thumbnail(?:_PNG)? end/i);
      if(!match)throw new PreviewError('This G-code has no embedded preview. Open its source STL or project 3MF.');
      const data=Uint8Array.from(atob(match[1].replace(/;|\s/g,'')),c=>c.charCodeAt(0));
      if(data.length>6*1024*1024||data[0]!==137||data[1]!==80)throw new PreviewError('The G-code thumbnail is unsupported.');
      await setThumbnail(new Blob([data],{type:'image/png'}),token);status('Embedded slicer thumbnail');
    }else throw new PreviewError('Preview STL, OBJ or 3MF files. Slice STEP/AMF in Bambu Studio first.');
  }catch(error){
    if(token!==generation||error.name==='AbortError')return;
    const message=error instanceof PreviewError?error.message:'Could not load this model. Try the original STL or a fresh project export.';
    if(thumbnailURL){setMode('image');status(message+' Showing the slicer image.');}
    else{setMode('empty');text('preview-empty-title','Preview unavailable');text('preview-empty-help',message);status(message);}
  }finally{if(token===generation){el('preview-loading').hidden=true;surface.setAttribute('aria-busy','false');}}
}
function stem(value){return String(value||'').replaceAll('\\','/').split('/').pop().replace(/\.(?:gcode\.)?3mf$|\.(?:gcode|stl|obj)$/i,'').toLowerCase();}
function matchJob(state){
  const printer=state?.printer;if(!printer||!printer.filename||printer.filename==='No active print')return null;
  const exact=library.filter(file=>supported(file)&&file.filename.toLowerCase()===printer.filename.toLowerCase());
  if(exact.length===1)return exact[0];
  const path=printer.telemetry?.reported?.gcode_file;
  const staged=path?library.filter(file=>file.staged?.path && file.staged.path.split('/').pop()===String(path).split('/').pop()):[];
  if(staged.length===1)return staged[0];
  const candidates=library.filter(file=>supported(file)&&stem(file.filename)===stem(printer.filename));
  return candidates.length===1?candidates[0]:null;
}
function showUnmatched(){
  ++generation;aborter?.abort();archive=null;record=null;source=null;modelName='';clearModel();setMode('empty');describe();updatePlates();
  text('preview-source','Current print');text('preview-empty-title','Current print preview');
  text('preview-empty-help','The current file preview loads automatically when the printer exposes it.');
  status('Waiting for the current print file');
}
function showPrinterPreview(preview){
  ++generation;aborter?.abort();archive=null;record=null;source=null;
  clearModel();modelName=preview.filename||latestState?.printer?.filename||'Current print';describe();updatePlates();
  thumbnailURL=preview.image_url;el('model-preview-thumbnail').src=thumbnailURL;
  el('preview-image-mode').disabled=false;setMode('image');
  text('preview-source','Current printer file');text('preview-geometry-info','Embedded slicer image · read automatically from the current print file');
  status('Current print · slicer preview');
}
function followCurrent(){followJob=true;loadedKey='';if(latestState)render(latestState);}
function render(state){
  latestState=state;
  const key=JSON.stringify([state.settings.printer.serial,state.printer.filename,state.printer.telemetry?.reported?.gcode_file,state.printer.telemetry?.reported?.subtask_id]);
  if(key!==jobKey){jobKey=key;if(followJob)loadedKey='';if(libraryReady)refreshLibrary(true).catch(()=>{});}
  if(!libraryReady)refreshLibrary().catch(()=>{});
  if(!followJob)return;
  const preview=state.print_preview||{};
  const match=library.find(file=>file.id===preview.library_id)||matchJob(state);
  const remote=preview.status==='ready'&&/^\/api\/print-preview\/[a-f0-9]{32}\.png$/.test(preview.image_url||'');
  const next=match?match.id+':'+match.sha256:remote?preview.image_url:'unmatched:'+key;
  if(next===loadedKey){
    if(!match&&!remote)status(preview.message||'Waiting for the current print file',preview.status==='loading');
    return;
  }
  loadedKey=next;
  if(match)load(PreviewSource.library(match),match,true);
  else if(remote)showPrinterPreview(preview);
  else {showUnmatched();status(preview.message||'Waiting for the current print file',preview.status==='loading');}
}
function applyLibrary(files){
  const signature=JSON.stringify(files.map(f=>[f.id,f.filename,f.sha256]));library=files;libraryReady=true;
  if(signature===librarySignature)return;
  librarySignature=signature;const selected=el('preview-library').value;
  el('preview-library').replaceChildren(new Option('Choose a saved model / sliced file…',''),...files.filter(supported).map(file=>new Option(file.filename,file.id)));
  if(library.some(f=>f.id===selected))el('preview-library').value=selected;
  if(followJob && latestState)render(latestState);
}
async function refreshLibrary(force=false){
  if(libraryPromise)return libraryPromise;
  if(libraryReady&&!force)return;
  libraryPromise=(async()=>{const response=await api('/api/print-files');applyLibrary(response.files);})().finally(()=>{libraryPromise=null;});
  return libraryPromise;
}
function openDialog(){
  if(dialog.open)return;
  el('preview-dialog-stage').append(surface);dialog.showModal();resize();if(model)resetView();
  refreshLibrary(false).catch(error=>status(error.message));
}
function closeDialog(){if(dialog.open)dialog.close();}
dialog.addEventListener('close',()=>{home.append(surface);resize();if(model)resetView();});
el('open-model-preview').addEventListener('click',openDialog);
el('preview-dialog-close').addEventListener('click',closeDialog);
el('preview-files-link').addEventListener('click',closeDialog);
el('preview-file-input').addEventListener('change',event=>{const file=event.target.files[0];if(file){load(PreviewSource.file(file));openDialog();}event.target.value='';});
el('preview-open-file').addEventListener('click',()=>el('preview-file-input').click());
el('preview-library').addEventListener('change',event=>{const selected=library.find(file=>file.id===event.target.value);if(selected)load(PreviewSource.library(selected),selected);});
el('preview-library-refresh').addEventListener('click',()=>refreshLibrary(true).catch(error=>notify(error.message,true)));
el('preview-follow-job').addEventListener('click',()=>{followCurrent();});
el('preview-model-mode').addEventListener('click',()=>{if(model){setMode('model');status('Project geometry · drag to rotate, scroll to zoom');}});
el('preview-image-mode').addEventListener('click',()=>{if(thumbnailURL){setMode('image');status('Embedded slicer preview');}});
el('preview-plate').addEventListener('change',()=>selectPlate(Number(el('preview-plate').value)).catch(error=>status(error.message)));
document.querySelectorAll('[data-preview-view]').forEach(button=>button.addEventListener('click',()=>resetView(button.dataset.previewView)));
el('preview-reset-home')?.addEventListener('click',()=>resetView());
el('preview-wireframe')?.addEventListener('click',()=>{
  if(!model||viewMode!=='model')return;
  wireframe=!wireframe;
  model.traverse(child=>{if(child.isMesh)for(const material of Array.isArray(child.material)?child.material:[child.material])if(material){material.wireframe=wireframe;material.needsUpdate=true;}});
  el('preview-wireframe').setAttribute('aria-pressed',String(wireframe));requestRender();
});
el('preview-selected-file').addEventListener('click',()=>{const file=typeof selectedPrintFile==='function'?selectedPrintFile():null;if(file){load(PreviewSource.library(file),file);openDialog();}});
function selectionChanged(file){el('file-model-preview-tools').hidden=!file||!supported(file);}
new ResizeObserver(resize).observe(surface);
el('model-preview-thumbnail').addEventListener('error',()=>{if(viewMode==='image'){setMode(model?'model':'empty');text('preview-empty-title','Image preview unavailable');text('preview-empty-help','Open the original model or another project export.');}});
window.addEventListener('hashchange',resize);
window.addEventListener('pagehide',()=>{aborter?.abort();if(renderFrame)cancelAnimationFrame(renderFrame);controls?.dispose();clearModel();renderer?.dispose();});
window.P1SPreview={render,libraryChanged:applyLibrary,selectionChanged,open:openDialog};
if(typeof currentState!=='undefined'&&currentState)render(currentState);
if(typeof selectedPrintFile==='function')selectionChanged(selectedPrintFile());
refreshLibrary().catch(()=>{text('preview-empty-help','Open a model file, or refresh the saved library.');});

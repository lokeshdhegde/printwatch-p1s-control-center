import { inflateSync, zipSync, strToU8 } from './vendor/three/examples/jsm/libs/fflate.module.js';

const MAX_IMAGE=6*1024*1024,MAX_MODEL=64*1024*1024,MAX_DIRECTORY=4*1024*1024;
const decoder=new TextDecoder();
export class PreviewError extends Error {}
const uint=(bytes)=>new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength);
function safePath(name){
  if(!name || name.includes('\\') || name.includes('\0') || name.startsWith('/') || name.split('/').includes('..'))throw new PreviewError('This archive contains an unsupported path.');
  return name;
}

export class PreviewSource {
  constructor(name,size,read){this.name=name;this.size=size;this.read=read;}
  range(start,end){
    if(!Number.isSafeInteger(start)||!Number.isSafeInteger(end)||start<0||end<start||end>this.size)throw new PreviewError('The model file is incomplete.');
    return this.read(start,end);
  }
  static file(file){return new PreviewSource(file.name,file.size,async(a,b)=>new Uint8Array(await file.slice(a,b).arrayBuffer()));}
  static library(record,signal){
    let whole=null;
    const url=`/api/print-files/${encodeURIComponent(record.id)}/download`;
    return new PreviewSource(record.filename,record.size,async(a,b)=>{
      if(whole)return whole.subarray(a,b);
      const response=await fetch(url,{headers:{Range:`bytes=${a}-${b-1}`,'X-Printwatch-Request':'1'},cache:'no-store',signal});
      if(!response.ok)throw new PreviewError('Could not read this saved file. Refresh the library and try again.');
      if(response.status!==206 && record.size>MAX_MODEL){await response.body?.cancel();throw new PreviewError('This server cannot read a large preview in parts. Open a smaller model file.');}
      const data=new Uint8Array(await response.arrayBuffer());
      if(response.status===206){
        const match=response.headers.get('Content-Range')?.match(/^bytes (\d+)-(\d+)\/(\d+)$/);
        if(!match||Number(match[1])!==a||Number(match[2])!==b-1||Number(match[3])!==record.size||data.length!==b-a)throw new PreviewError('The saved file changed. Refresh the library and try again.');
        return data;
      }
      if(data.length!==record.size)throw new PreviewError('The saved file is incomplete.');
      whole=data;return data.subarray(a,b);
    });
  }
}

export class PreviewArchive {
  constructor(source){this.source=source;this.entries=[];this.directoryOffset=0;}
  async open(){
    const source=this.source,start=Math.max(0,source.size-65557),tail=await source.range(start,source.size),view=uint(tail);
    let eocd=-1;
    for(let i=tail.length-22;i>=0;i--){if(view.getUint32(i,true)===0x06054b50 && i+22+view.getUint16(i+20,true)===tail.length){eocd=i;break;}}
    if(eocd<0)throw new PreviewError('This is not a complete 3MF archive.');
    const count=view.getUint16(eocd+10,true),length=view.getUint32(eocd+12,true),offset=view.getUint32(eocd+16,true);
    if(view.getUint16(eocd+4,true)||view.getUint16(eocd+6,true)||count===65535||count>10000||length>MAX_DIRECTORY||offset+length>start+eocd)throw new PreviewError('This archive is too large or uses an unsupported ZIP layout.');
    this.directoryOffset=offset;
    const bytes=await source.range(offset,offset+length),directory=uint(bytes),names=new Set();let cursor=0;
    for(let index=0;index<count;index++){
      if(cursor+46>bytes.length||directory.getUint32(cursor,true)!==0x02014b50)throw new PreviewError('Invalid 3MF file directory.');
      const nameLength=directory.getUint16(cursor+28,true),extraLength=directory.getUint16(cursor+30,true),commentLength=directory.getUint16(cursor+32,true);
      if(cursor+46+nameLength+extraLength+commentLength>bytes.length)throw new PreviewError('Incomplete 3MF file directory.');
      const name=safePath(decoder.decode(bytes.subarray(cursor+46,cursor+46+nameLength)));
      if(names.has(name))throw new PreviewError('The archive contains duplicate file names.');names.add(name);
      this.entries.push({name,flags:directory.getUint16(cursor+8,true),method:directory.getUint16(cursor+10,true),compressed:directory.getUint32(cursor+20,true),size:directory.getUint32(cursor+24,true),offset:directory.getUint32(cursor+42,true)});
      cursor+=46+nameLength+extraLength+commentLength;
    }
    return this;
  }
  async extract(entry,limit=MAX_MODEL){
    if(!entry||entry.size>limit||entry.compressed>limit||entry.flags&1||![0,8].includes(entry.method))throw new PreviewError('This preview entry is too large or unsupported.');
    const header=await this.source.range(entry.offset,entry.offset+30),view=uint(header);
    if(view.getUint32(0,true)!==0x04034b50)throw new PreviewError('Invalid 3MF entry header.');
    const start=entry.offset+30+view.getUint16(26,true)+view.getUint16(28,true);
    if(start+entry.compressed>this.directoryOffset)throw new PreviewError('Invalid 3MF entry bounds.');
    const compressed=await this.source.range(start,start+entry.compressed);
    let data;
    try{data=entry.method===0?compressed:inflateSync(compressed,new Uint8Array(entry.size));}
    catch{throw new PreviewError('Could not decompress this preview.');}
    if(data.length!==entry.size)throw new PreviewError('The preview entry is incomplete.');
    return data;
  }
  plates(){return [...new Set(this.entries.map(e=>e.name.match(/^Metadata\/plate_(\d+)(?:_small)?\.png$/i)?.[1]).filter(Boolean).map(Number))].sort((a,b)=>a-b);}
  thumbnailEntry(plate=1){
    for(const name of [`Metadata/plate_${plate}.png`,`Metadata/plate_${plate}_small.png`,'Metadata/thumbnail.png','Auxiliaries/.thumbnails/thumbnail_3mf.png']){
      const entry=this.entries.find(e=>e.name.toLowerCase()===name.toLowerCase() && e.size<=MAX_IMAGE);
      if(entry)return entry;
    }
    return null;
  }
  hasGeometry(){return this.entries.some(e=>e.name.toLowerCase().endsWith('.model')&&e.size>0);}
  async thumbnail(plate=1){
    const entry=this.thumbnailEntry(plate);if(!entry)return null;
    const data=await this.extract(entry,MAX_IMAGE);
    if(data[0]!==137||data[1]!==80||data[2]!==78||data[3]!==71)throw new PreviewError('The embedded plate image is not a PNG.');
    return new Blob([data],{type:'image/png'});
  }
  async geometryPackage(){
    const entries=this.entries.filter(e=>/^3D\/.*\.model$/i.test(e.name));
    if(!entries.length)return null;
    if(entries.length>128||entries.reduce((sum,e)=>sum+e.size,0)>MAX_MODEL)throw new PreviewError('The project is too detailed for this browser preview. Use its slicer thumbnail.');
    const models=[];
    for(const entry of entries){
      const text=decoder.decode(await this.extract(entry));
      if(/<!DOCTYPE|<!ENTITY/i.test(text))throw new PreviewError('Unsupported model XML declarations.');
      const document=new DOMParser().parseFromString(text,'application/xml');
      if(document.querySelector('parsererror')||document.documentElement.localName!=='model')throw new PreviewError('Invalid 3MF model XML.');
      models.push({name:entry.name,document});
    }
    return flattenModels(models);
  }
}

// Bambu projects use the 3MF Production extension: components may reference
// objects in other .model parts with the same local IDs. Qualify and flatten
// those resources before passing the geometry to Three's core 3MF loader.
export function flattenModels(models){
  const root=models.find(m=>/^3D\/[^/]+\.model$/i.test(m.name));
  if(!root)throw new PreviewError('The archive has no root model.');
  const resources=model=>[...model.document.documentElement.children].find(e=>e.localName==='resources');
  const namespace='http://schemas.microsoft.com/3dmanufacturing/production/2015/06';
  const ids=new Map(),objects=new Map();let next=1,triangles=0;
  const key=(name,id)=>name+'#'+id;
  for(const model of models){
    if((model.document.documentElement.getAttribute('unit')||'millimeter')!==(root.document.documentElement.getAttribute('unit')||'millimeter'))throw new PreviewError('Mixed model units are unsupported. Use the slicer thumbnail.');
    for(const resource of resources(model)?.children || []){
      const identity=resource.getAttribute('id');if(!identity)continue;
      ids.set(key(model.name,identity),String(next++));
      if(resource.localName==='object')objects.set(key(model.name,identity),resource);
    }
    triangles+=model.document.getElementsByTagNameNS('*','triangle').length;
  }
  if(!triangles)return null;
  if(models.reduce((n,m)=>n+m.document.getElementsByTagNameNS('*','component').length+m.document.getElementsByTagNameNS('*','item').length,0)>2048)throw new PreviewError('The project contains too many model instances. Use the slicer thumbnail.');
  if(triangles>600000||objects.size>1024)throw new PreviewError('This model exceeds the interactive detail limit. Use the slicer thumbnail.');
  const resolve=(from,path)=>{
    if(!path)return from;
    const parts=(path.startsWith('/')?path.slice(1):from.slice(0,from.lastIndexOf('/')+1)+path).split('/'),result=[];
    for(const part of parts){if(part==='..'){if(!result.length)throw new PreviewError('Invalid component path.');result.pop();}else if(part&&part!=='.')result.push(part);}
    return result.join('/');
  };
  const reference=(model,element)=>key(resolve(model.name,element.getAttributeNS(namespace,'path')||element.getAttribute('p:path')),element.getAttribute('objectid'));
  const visiting=new Set(),visited=new Set();
  function check(identity,depth=0){
    if(depth>32||visiting.has(identity))throw new PreviewError('This project has invalid recursive components.');
    if(visited.has(identity))return;
    const object=objects.get(identity);if(!object)throw new PreviewError('A linked model part is missing.');
    visiting.add(identity);
    const model=models.find(m=>identity.startsWith(m.name+'#'));
    for(const component of object.getElementsByTagNameNS('*','component'))check(reference(model,component),depth+1);
    visiting.delete(identity);visited.add(identity);
  }
  for(const identity of objects.keys())check(identity);
  const merged=[];
  for(const model of models){
    for(const resource of resources(model)?.children || []){
      const clone=resource.cloneNode(true);
      if(clone.hasAttribute('id'))clone.setAttribute('id',ids.get(key(model.name,clone.getAttribute('id'))));
      for(const element of [clone,...clone.getElementsByTagName('*')]){
        if(element.hasAttribute('objectid')){
          const id=ids.get(reference(model,element));if(!id)throw new PreviewError('A linked model object is missing.');
          element.setAttribute('objectid',id);element.removeAttributeNS(namespace,'path');element.removeAttribute('p:path');
        }
        for(const attribute of ['pid','texid','displaypropertiesid']){
          if(element.hasAttribute(attribute)){const id=ids.get(key(model.name,element.getAttribute(attribute)));if(id)element.setAttribute(attribute,id);}
        }
      }
      merged.push(clone);
    }
  }
  const rootResources=resources(root);if(!rootResources)throw new PreviewError('No model resources were found.');
  rootResources.replaceChildren(...merged.map(e=>root.document.importNode(e,true)));
  for(const item of root.document.getElementsByTagNameNS('*','item')){
    const id=ids.get(reference(root,item));if(!id)throw new PreviewError('A build object is missing.');item.setAttribute('objectid',id);
  }
  const xml=new XMLSerializer().serializeToString(root.document);
  const relationship='<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="model" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel" Target="/3D/3dmodel.model"/></Relationships>';
  const bytes=zipSync({'_rels/.rels':strToU8(relationship),'3D/3dmodel.model':strToU8(xml)},{level:0});
  return {bytes,triangles,unit:root.document.documentElement.getAttribute('unit')||'millimeter'};
}

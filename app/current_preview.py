"""Read the current print's own preview. Never publishes printer commands."""
from __future__ import annotations
import base64
import ftplib
import hashlib
import io
import json
import re
import threading
import tempfile
import time
import zipfile
from pathlib import Path, PurePosixPath
from PIL import Image
from app.print_files import PrinterFTPS, MAX_PRINT_UPLOAD

BLOCK=256*1024
MAX_READ=12*1024*1024
MAX_IMAGE=6*1024*1024


def stem(value):
    return re.sub(r'[^a-z0-9]','',re.sub(r'\.(?:gcode\.)?3mf$|\.gcode$','',PurePosixPath(str(value).replace('\\','/')).name,flags=re.I).lower())


def valid_path(path):
    return path.startswith('/') and '..' not in PurePosixPath(path).parts and not any(ord(c)<32 for c in path) and '\\' not in path


def read_range(config,path,start,length):
    """Bounded REST/RETR read; a dedicated session closes after this block."""
    with PrinterFTPS(config) as ftp:
        ftp.voidcmd('TYPE I')
        connection=None
        try:
            connection=ftp.transfercmd('RETR '+path,rest=start if start else None)
            connection.settimeout(8)
            data=bytearray()
            while len(data)<length:
                chunk=connection.recv(min(65536,length-len(data)))
                if not chunk:break
                data.extend(chunk)
            if len(data)!=length:raise ValueError('Incomplete preview read.')
            return bytes(data)
        finally:
            if connection:connection.close()
            # Closing this read-only session avoids waiting for the rest of a
            # large archive after the requested byte range has arrived.
            ftp.close()


def download_thumbnail(config,path,size,plate):
    """P1 firmware may reject REST (502); a regular RETR works without it."""
    return read_remote_archive(config, path, size, lambda stream: extract_thumbnail(stream, plate))


def read_remote_archive(config, path, size, extract):
    """Read selected archive members, with a bounded fallback for older FTPS servers."""
    if not 0<size<=MAX_PRINT_UPLOAD:
        raise ValueError('Current file exceeds the 512 MB download limit.')
    # Small print archives cost less to read once than several FTPS sessions.
    # More importantly, this path never depends on FTP REST support.
    if size<=MAX_READ:
        return extract(io.BytesIO(read_range(config,path,0,size)))
    try:
        with RemoteArchive(config,path,size) as archive:
            return extract(archive)
    except ftplib.error_perm as error:
        if str(error)[:3] not in {'500','501','502','504'}:
            raise
    except ValueError as error:
        if str(error) not in {'Preview exceeded its read budget.','Preview archive directory is too large.'}:
            raise
    # Keep large fallbacks off the heap and out of the user's file library.
    # The temporary archive disappears immediately after extracting its image.
    with tempfile.SpooledTemporaryFile(max_size=8*1024*1024) as temporary:
        with PrinterFTPS(config) as ftp:
            connection=None
            try:
                connection=ftp.transfercmd('RETR '+path)
                connection.settimeout(8)
                total=0;deadline=time.monotonic()+180
                while total<size:
                    if time.monotonic()>deadline:raise TimeoutError('Preview download timed out.')
                    chunk=connection.recv(min(65536,size-total))
                    if not chunk:raise ValueError('Incomplete preview read.')
                    temporary.write(chunk);total+=len(chunk)
            finally:
                if connection:connection.close()
                ftp.close()
        temporary.seek(0)
        return extract(temporary)


class RemoteArchive(io.RawIOBase):
    def __init__(self,config,path,size):
        self.config=config;self.path=path;self.size=size;self.position=0;self.blocks={};self.total=0
    def seekable(self):return True
    def readable(self):return True
    def tell(self):return self.position
    def seek(self,offset,whence=0):
        target=offset if whence==0 else self.position+offset if whence==1 else self.size+offset
        if not 0<=target<=self.size:raise ValueError('Invalid archive offset.')
        self.position=target;return target
    def read(self,length=-1):
        if length<0:length=self.size-self.position
        length=min(length,self.size-self.position)
        if length>4*1024*1024:raise ValueError('Preview archive directory is too large.')
        result=bytearray()
        while len(result)<length:
            index=self.position//BLOCK
            if index not in self.blocks:
                size=min(BLOCK,self.size-index*BLOCK)
                if self.total+size>MAX_READ:raise ValueError('Preview exceeded its read budget.')
                self.blocks[index]=read_range(self.config,self.path,index*BLOCK,size);self.total+=size
            block=self.blocks[index];start=self.position%BLOCK;chunk=block[start:start+length-len(result)]
            if not chunk:break
            result.extend(chunk);self.position+=len(chunk)
        return bytes(result)


def extract_thumbnail(stream,plate=1):
    with zipfile.ZipFile(stream) as archive:
        if len(archive.infolist())>10000:raise ValueError('Too many archive entries.')
        names=archive.namelist()
        preferred=[f'Metadata/plate_{plate}.png',f'Metadata/plate_{plate}_small.png','Metadata/thumbnail.png','Auxiliaries/.thumbnails/thumbnail_3mf.png']
        name=next((name for name in preferred if name in names),None)
        if not name:
            name=next((name for name in names if re.fullmatch(r'Metadata/plate_\d+\.png',name)),None)
        if not name:raise ValueError('No slicer thumbnail is embedded in this file.')
        if archive.getinfo(name).file_size>MAX_IMAGE:raise ValueError('Preview image is too large.')
        with archive.open(name) as image:data=image.read(MAX_IMAGE+1)
        return clean_png(data)


def clean_png(data):
    if len(data)>MAX_IMAGE:raise ValueError('Preview image is too large.')
    with Image.open(io.BytesIO(data)) as image:
        if image.width*image.height>4096**2:raise ValueError('Preview dimensions are too large.')
        image.load();output=io.BytesIO();image.convert('RGBA').save(output,format='PNG');return output.getvalue()


class CurrentPreview:
    def __init__(self,directory):
        self.root=Path(directory);self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.lock=threading.RLock();self.worker=None;self.identity=None;self.retry_at=0
        self.value={'status':'idle','image_url':None,'filename':None,'message':'Waiting for a print file.'}

    def snapshot(self,printer,config,library):
        raw=printer.get('telemetry',{}).get('reported',{})
        filename=printer.get('filename') or ''
        active=printer.get('state') in {'RUNNING','PAUSE','PREPARE','SLICING','FINISH'}
        key=json.dumps([config.serial,config.host,filename,raw.get('task_id'),raw.get('subtask_id'),raw.get('gcode_file')],sort_keys=True)
        identity=hashlib.sha256(key.encode()).hexdigest()[:32]
        with self.lock:
            if not active or filename in {'','No active print'}:return {'status':'idle','image_url':None,'filename':None,'message':'Waiting for a print file.'}
            if identity!=self.identity:
                self.identity=identity;self.retry_at=0
                self.value={'status':'waiting','image_url':None,'filename':filename,'message':'Locating the current print file.'}
            cached=self.root/(identity+'.png')
            if cached.exists():
                self.value.update(status='ready',image_url=f'/api/print-preview/{identity}.png',message='Current print slicer preview')
            elif printer.get('fresh') and time.monotonic()>=self.retry_at and not (self.worker and self.worker.is_alive()):
                self.retry_at=time.monotonic()+90;self.value.update(status='loading',message='Reading the current print preview…')
                copied=config.model_copy(deep=True)
                self.worker=threading.Thread(target=self._load,args=(identity,filename,dict(raw),copied,library),name='printwatch-current-preview',daemon=True);self.worker.start()
            return dict(self.value)

    def _load(self,identity,filename,raw,config,library):
        try:
            plate_match=re.search(r'plate_(\d+)\.gcode',str(raw.get('gcode_file','')))
            plate=int(plate_match[1]) if plate_match else 1
            candidates=[r for r in library.records() if r['kind']=='3mf' and stem(r['filename'])==stem(filename)]
            local=candidates[0] if len(candidates)==1 else None
            if local:
                data=extract_thumbnail(library.path(local),plate)
                name=local['filename'];library_id=local['id']
            else:
                if not config.host or not config.access_code:raise ValueError('Save the printer IP and access code to read its preview.')
                requested=str(raw.get('gcode_file') or '')
                direct=requested if requested.startswith('/') else '/'+requested
                paths=[]
                with PrinterFTPS(config) as ftp:
                    ftp.voidcmd('TYPE I')
                    reported_paths=[direct,'/cache/'+PurePosixPath(direct).name]
                    # gcode_file can instead identify an entry inside the 3MF.
                    if '/Metadata/' in direct:reported_paths=[]
                    for candidate in dict.fromkeys(reported_paths):
                        if not valid_path(candidate) or not candidate.lower().endswith(('.3mf','.gcode')):continue
                        try:
                            size=ftp.size(candidate)
                            if size:
                                paths.append((candidate,size));break
                        except ftplib.error_perm:pass
                    if not paths:
                        for directory in ('/cache','/'):
                            try:names=ftp.nlst(directory)
                            except Exception:continue
                            for value in names[:1000]:
                                name=PurePosixPath(value).name
                                if not name.lower().endswith(('.3mf','.gcode')) or stem(name)!=stem(filename):continue
                                path=directory.rstrip('/')+'/'+name
                                if not valid_path(path):continue
                                try:
                                    size=ftp.size(path)
                                    if size:paths.append((path,size))
                                except Exception:continue
                paths=list(dict.fromkeys(paths))
                if len(paths)!=1:raise ValueError('The printer has not exposed an unambiguous current file yet. Its preview will retry automatically.')
                path,size=paths[0]
                if not 0<size<=1024**3:raise ValueError('Unsupported current print-file size.')
                if path.lower().endswith('.3mf'):
                    data=download_thumbnail(config,path,size,plate)
                else:
                    header=read_range(config,path,0,min(size,1024*1024)).decode('utf-8','ignore')
                    match=re.search(r';\s*thumbnail(?:_PNG)? begin[^\n]*\n([\s\S]*?);\s*thumbnail(?:_PNG)? end',header,re.I)
                    if not match:raise ValueError('This G-code has no embedded preview image.')
                    data=clean_png(base64.b64decode(re.sub(r'[;\s]','',match[1]),validate=True))
                name=PurePosixPath(path).name;library_id=None
            target=self.root/(identity+'.png');temporary=target.with_suffix('.tmp')
            temporary.write_bytes(data);temporary.chmod(0o600);temporary.replace(target)
            with self.lock:
                if self.identity==identity:self.value.update(status='ready',image_url=f'/api/print-preview/{identity}.png',filename=name,library_id=library_id,message='Current print slicer preview')
            for old in sorted(self.root.glob('*.png'),key=lambda p:p.stat().st_mtime,reverse=True)[16:]:
                try:old.unlink()
                except OSError:pass
        except Exception as error:
            message=str(error) if isinstance(error,ValueError) else (
                'Printer SD-file read timed out. Retrying automatically.' if isinstance(error,TimeoutError) else
                'Printer file access was refused. Retrying automatically.' if isinstance(error,ftplib.error_perm) else
                'Could not read the printer preview yet. Retrying automatically.')
            with self.lock:
                if self.identity==identity:self.value.update(status='waiting',message=message)

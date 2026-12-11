"""Local sliced-file library and implicit FTPS transfer to the printer SD card."""
from __future__ import annotations

import ftplib
import hashlib
import io
import json
import os
import re
import socket
import struct
import threading
import time
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from app.printer import tls_context

MAX_PRINT_UPLOAD=512*1024*1024
MAX_LIBRARY_BYTES=2*1024*1024*1024
MAX_SD_PATH=1024
MAX_SD_ENTRIES=500
PLATE=re.compile(r'^Metadata/plate_([1-9][0-9]{0,2})\.gcode$')
MODEL_EXTENSIONS={'.stl','.obj','.step','.stp','.amf'}
SD_LIST_ENTRY=re.compile(r'^([d-])[rwxstST-]{9}[+@.]?\s+\d+\s+\S+\s+\S+\s+(\d{1,20})\s+\S+\s+\d+\s+\S+ (.+)$')


def file_sha256(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def atomic_json(path,value):
    temporary=path.with_suffix('.tmp')
    fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,'w') as file:json.dump(value,file)
    temporary.replace(path)


def safe_name(name):
    if not isinstance(name,str) or not name or len(name)>180 or any(ord(c)<32 for c in name):raise ValueError('Use a valid print-file name.')
    return Path(name.replace('\\','/')).name


def remote_name(name):
    if not isinstance(name,str) or '/' in name or name.startswith('.'):
        raise ValueError('Select a supported print file from the SD cache.')
    return sd_print_path('/cache/'+name)


def sd_path(path):
    if path=='/':
        return path
    if not isinstance(path,str) or not path.startswith('/') or len(path)>MAX_SD_PATH:
        raise ValueError('Choose an absolute path on the printer SD card.')
    parts=path[1:].split('/')
    if len(parts)>16 or any(
        not part or part in {'.','..'} or len(part)>180 or '\\' in part
        or any(ord(character)<32 or ord(character)==127 for character in part)
        for part in parts
    ):
        raise ValueError('Invalid printer SD path.')
    return path


def sd_print_path(path):
    path=sd_path(path)
    if not path.lower().endswith(('.3mf','.gcode')):
        raise ValueError('Choose a 3MF or G-code file from the printer SD card.')
    return path


def read_small(archive,name,limit=1024*1024):
    item=archive.getinfo(name)
    if item.file_size>limit:raise ValueError('Print metadata is too large.')
    with archive.open(item) as stream:return stream.read(limit+1)


def model_metadata(path,filename):
    extension=Path(filename.lower()).suffix
    with path.open('rb') as stream:head=stream.read(65536)
    valid=False
    if extension=='.stl':
        binary=len(head)>=84 and 84+50*struct.unpack('<I',head[80:84])[0]==path.stat().st_size
        valid=binary or (head.lstrip().lower().startswith(b'solid') and b'facet' in head.lower() and b'vertex' in head.lower())
    elif extension=='.obj':valid=bool(re.search(rb'(?:^|\n)\s*v\s+[-+.0-9]',head))
    elif extension in {'.step','.stp'}:valid=b'ISO-10303-21;' in head.upper()
    elif extension=='.amf':valid=bool(re.search(rb'<amf(?:\s|>)',head,re.I)) and b'<!DOCTYPE' not in head.upper() and b'<!ENTITY' not in head.upper()
    if not valid:raise ValueError('This does not look like a supported model. Export STL, OBJ, STEP, AMF or 3MF from your model editor.')
    return {'kind':extension[1:],'needs_slicing':True,'plates':[],'printer_model':None,'nozzle_diameter':None}


def metadata(path,filename,allow_unsliced=False):
    if Path(filename.lower()).suffix in MODEL_EXTENSIONS:
        if not allow_unsliced:raise ValueError('This model is not sliced. Open it in Bambu Studio first.')
        return model_metadata(path,filename)
    if filename.lower().endswith('.gcode'):
        with path.open('rb') as file:head=file.read(65536)
        if b'\0' in head or not re.search(rb'(?:^|\n)\s*(?:[GMT][0-9]|;)',head):raise ValueError('This is not a text G-code file.')
        return {'kind':'gcode','plates':[{'number':1,'path':None,'name':'G-code','materials':[]}],'printer_model':None,'nozzle_diameter':None}
    try:
        with zipfile.ZipFile(path) as archive:
            items=archive.infolist()
            if len(items)>10000 or sum(item.file_size for item in items)>1024**3:raise ValueError('This sliced archive is too large to inspect.')
            if len({item.filename for item in items})!=len(items):raise ValueError('Archive contains duplicate entries. Export a fresh sliced file.')
            for item in items:
                parts=PurePosixPath(item.filename).parts
                if '..' in parts or item.filename.startswith(('/','\\')) or '\\' in item.filename:raise ValueError('Archive contains an unsafe path.')
            plates=[]
            for item in items:
                match=PLATE.fullmatch(item.filename)
                if match:
                    if item.file_size>MAX_PRINT_UPLOAD:raise ValueError('A plate exceeds the G-code size limit.')
                    plates.append({'number':int(match[1]),'path':item.filename,'name':f'Plate {match[1]}','materials':[]})
            if not plates:
                if not allow_unsliced:raise ValueError('This 3MF is not sliced. Export a sliced .gcode.3mf from Bambu Studio or OrcaSlicer first.')
                if not any(item.filename.lower().startswith('3d/') and item.filename.lower().endswith('.model') and item.file_size for item in items):raise ValueError('This 3MF contains no model or sliced plates.')
                return {'kind':'3mf','needs_slicing':True,'plates':[],'printer_model':None,'nozzle_diameter':None}
            model=nozzle=None
            if 'Metadata/project_settings.config' in archive.namelist():
                try:
                    settings=json.loads(read_small(archive,'Metadata/project_settings.config'))
                    if not isinstance(settings,dict):settings={}
                    model=settings.get('printer_model') or settings.get('printer_settings_id')
                    nozzle=settings.get('nozzle_diameter')
                    if isinstance(nozzle,list):nozzle=nozzle[0] if nozzle else None
                except (ValueError,TypeError):pass
            if 'Metadata/slice_info.config' in archive.namelist():
                raw=read_small(archive,'Metadata/slice_info.config')
                if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise ValueError('Unsupported XML declarations in print metadata.')
                try:
                    root=ElementTree.fromstring(raw)
                    for element in root.iter('plate'):
                        values={node.get('key'):node.get('value') for node in element.findall('metadata')}
                        number=values.get('index') or values.get('plate_index') or values.get('plater_id')
                        if number is None and len(plates)==1:number=str(plates[0]['number'])
                        plate=next((item for item in plates if str(item['number'])==number),None)
                        if not plate:continue
                        plate['name']=(values.get('plate_name') or values.get('plater_name') or plate['name'])[:120]
                        plate['estimated_seconds']=positive_number(values.get('prediction'))
                        plate['weight_g']=positive_number(values.get('weight'))
                        for filament in list(element.iter('filament'))[:16]:
                            plate['materials'].append({'id':filament.get('id'),'type':(filament.get('type') or 'Filament')[:32],'color':(filament.get('color') or '')[:16],'used_g':positive_number(filament.get('used_g'))})
                except ElementTree.ParseError:raise ValueError('Invalid sliced plate metadata.') from None
            return {'kind':'3mf','plates':sorted(plates,key=lambda p:p['number']),'printer_model':str(model)[:120] if model else None,'nozzle_diameter':str(nozzle)[:16] if nozzle else None}
    except zipfile.BadZipFile:raise ValueError('Invalid 3MF archive. Choose a complete sliced print file.') from None


def positive_number(value):
    try:
        value=float(value)
        return round(value,2) if 0<=value<=10**8 else None
    except (ValueError,TypeError):return None


class PrinterFTPS(ftplib.FTP_TLS):
    """P1 implicit TLS on 990, including TLS-session reuse for data sockets."""
    def __init__(self,config):
        super().__init__(context=tls_context(config.verify_tls),timeout=12)
        self.host=config.host
        raw=socket.create_connection((config.host,990),timeout=12)
        try:self.sock=self.context.wrap_socket(raw,server_hostname=config.host)
        except Exception:raw.close();raise
        self.af=self.sock.family
        self.file=self.sock.makefile('r',encoding=self.encoding)
        self.welcome=self.getresp()
        try:
            self.login('bblp',config.access_code)
            self.voidcmd('TYPE I')
            self.prot_p()
            self.set_pasv(True)
        except Exception:self.close();raise

    def ntransfercmd(self,cmd,rest=None):
        connection,size=ftplib.FTP.ntransfercmd(self,cmd,rest)
        if self._prot_p:
            try:connection=self.context.wrap_socket(connection,server_hostname=self.host,session=self.sock.session)
            except Exception:connection.close();raise
        return connection,size


def ftps_upload(config,local,path,progress,stop):
    with PrinterFTPS(config) as ftp:
        try:ftp.cwd('/cache')
        except ftplib.error_perm:
            ftp.mkd('/cache');ftp.cwd('/cache')
        target=PurePosixPath(path).name
        temporary=target+'.part'
        def block(data):
            if stop.is_set():raise InterruptedError('Transfer stopped.')
            progress(len(data))
        try:
            with local.open('rb') as source:ftp.storbinary('STOR '+temporary,source,blocksize=65536,callback=block)
            if ftp.size(temporary)!=local.stat().st_size:raise RuntimeError('Printer SD file size does not match the upload.')
            ftp.rename(temporary,target)
        except Exception:
            try:ftp.delete(temporary)
            except Exception:pass
            raise


def ftps_browse(config,path='/cache'):
    path=sd_path(path)
    parent=PurePosixPath(path).parent.as_posix() if path!='/' else None
    entries={}
    truncated=False

    def add_entry(kind,name,size):
        nonlocal truncated
        if '/' in name:
            return
        try:
            entry_path=sd_path(path.rstrip('/')+'/'+name)
        except ValueError:
            return
        if entry_path in entries:
            return
        if len(entries)>=MAX_SD_ENTRIES:
            truncated=True
            return
        importable=(kind=='file' and name.lower().endswith(('.3mf','.gcode'))
                    and (size is None or 0<size<=MAX_PRINT_UPLOAD))
        entries[entry_path]={'name':name,'path':entry_path,'kind':kind,'size':size,'importable':importable}

    def read_entry(line):
        match=SD_LIST_ENTRY.fullmatch(line)
        if match:
            mode,size,name=match.groups()
            kind='directory' if mode=='d' else 'file'
            add_entry(kind,name,None if kind=='directory' else int(size))

    with PrinterFTPS(config) as ftp:
        try:
            ftp.cwd(path)
        except ftplib.error_perm as error:
            # A newly formatted card may have no cache directory yet.
            if path!='/cache' or not str(error).startswith('550'):
                raise
        else:
            ftp.retrlines('LIST',read_entry)

    ordered=sorted(entries.values(),key=lambda item:(item['kind']!='directory',item['name'].casefold(),item['name']))
    files=[{key:item[key] for key in ('name','path','size')} for item in ordered if item['importable']]
    return {'path':path,'parent':parent,'entries':ordered,'files':files,'truncated':truncated}


def ftps_download(config,remote,path,progress,stop):
    with PrinterFTPS(config) as ftp:
        ftp.voidcmd('TYPE I')
        size=ftp.size(remote)
        if not size or size>MAX_PRINT_UPLOAD:raise ValueError('The SD file is empty or exceeds 512 MB.')
        total=0
        with path.open('xb') as output:
            path.chmod(0o600)
            def block(raw):
                nonlocal total
                total+=len(raw)
                if stop.is_set() or total>MAX_PRINT_UPLOAD:raise ValueError('SD import stopped or exceeded its size limit.')
                output.write(raw);progress(total,size)
            ftp.retrbinary('RETR '+remote,block,blocksize=65536)
        if path.stat().st_size!=size:raise ValueError('The SD file download was incomplete.')


class PrintFiles:
    def __init__(self,directory):
        self.root=Path(directory);self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.root.chmod(0o700)
        self.lock=threading.RLock();self.stop_event=threading.Event();self.worker=None;self.job=None

    def records(self):
        records=[]
        for path in self.root.glob('*/record.json'):
            try:
                record=json.loads(path.read_text())
                if record.get('id')==path.parent.name:records.append(record)
            except (ValueError,OSError):pass
        return sorted(records,key=lambda r:r['created_at'],reverse=True)[:50]

    def get(self,identity):
        if not re.fullmatch(r'[0-9a-f]{32}',identity):raise ValueError('Unknown print file.')
        try:record=json.loads((self.root/identity/'record.json').read_text())
        except (ValueError,OSError):raise ValueError('Unknown print file.') from None
        return record

    def path(self,record):
        extension='.'+record['kind']
        if extension not in MODEL_EXTENSIONS|{'.3mf','.gcode'}:raise ValueError('Unknown local file format.')
        return self.root/record['id']/('print'+extension)

    def reserve(self,filename):
        filename=safe_name(filename)
        extension=Path(filename.lower()).suffix
        if extension not in MODEL_EXTENSIONS|{'.3mf','.gcode'}:raise ValueError('Choose STL, 3MF, OBJ, STEP, AMF or sliced G-code.')
        if len(self.records())>=50:raise ValueError('The local print library has reached its 50-file limit.')
        identity=uuid.uuid4().hex;directory=self.root/identity;directory.mkdir(mode=0o700)
        return identity,filename,directory/('print'+extension)

    def finish(self,identity,filename,path):
        size=path.stat().st_size
        if not size or size>MAX_PRINT_UPLOAD:raise ValueError('Choose a nonempty print file under 512 MB.')
        total=sum(self.path(record).stat().st_size for record in self.records() if self.path(record).exists())
        if total+size>MAX_LIBRARY_BYTES:raise ValueError('The local print library has reached its 2 GB limit.')
        record={'id':identity,'filename':filename,'size':size,'created_at':time.time(),'sha256':file_sha256(path),**metadata(path,filename,allow_unsliced=True),'staged':None}
        path.chmod(0o600);atomic_json(self.root/identity/'record.json',record)
        return record

    def snapshot(self):
        with self.lock:return {'files':self.records(),'transfer':dict(self.job) if self.job else None}

    def stage(self,identity,config):
        record=self.get(identity)
        if record.get('needs_slicing'):raise ValueError('Slice this model in Bambu Studio before sending it to the printer.')
        with self.lock:
            if self.worker and self.worker.is_alive():raise ValueError('A print-file transfer is already running.')
            extension='.gcode' if record['kind']=='gcode' else '.gcode.3mf'
            # A resend gets a new SD name so it cannot overwrite an in-use file.
            remote='/cache/printwatch_'+identity+'_'+uuid.uuid4().hex[:8]+extension
            self.job={'file_id':identity,'status':'uploading','sent':0,'total':record['size'],'error':None}
            def run():
                try:
                    if file_sha256(self.path(record))!=record['sha256']:raise ValueError('The local file changed. Import it again.')
                    def progress(amount):
                        with self.lock:self.job['sent']+=amount
                    ftps_upload(config,self.path(record),remote,progress,self.stop_event)
                    record['staged']={'serial':config.serial,'host':config.host,'path':remote,'at':time.time()}
                    atomic_json(self.root/identity/'record.json',record)
                    with self.lock:self.job.update(status='completed',sent=record['size'])
                except Exception:
                    with self.lock:self.job.update(status='failed',error='SD transfer failed. Check the LAN access code, SD card, port 990 and LAN Only + Developer Mode. Importing alone never starts a print.')
            self.worker=threading.Thread(target=run,name='printwatch-file-transfer',daemon=True);self.worker.start()
            return dict(self.job)

    def close(self):
        self.stop_event.set()
        if self.worker:self.worker.join(timeout=3)

    def import_sd(self,name,config,*,remote_path=None):
        import shutil
        remote=sd_print_path(remote_path) if remote_path is not None else remote_name(name)
        name=PurePosixPath(remote).name
        with self.lock:
            if self.worker and self.worker.is_alive():raise ValueError('A print-file transfer is already running.')
            identity,name,path=self.reserve(name)
            self.job={'file_id':identity,'status':'downloading','sent':0,'total':0,'error':None}
            def run():
                try:
                    def progress(sent,total):
                        with self.lock:self.job.update(sent=sent,total=total)
                    ftps_download(config,remote,path,progress,self.stop_event)
                    record=self.finish(identity,name,path)
                    if PurePosixPath(remote).parent.as_posix()=='/cache' and not name.startswith('.') and not record.get('needs_slicing'):
                        record['staged']={'serial':config.serial,'host':config.host,'path':remote,'at':time.time()}
                        atomic_json(self.root/identity/'record.json',record)
                    with self.lock:self.job.update(status='completed',sent=record['size'],total=record['size'])
                except Exception:
                    shutil.rmtree(self.root/identity,ignore_errors=True)
                    with self.lock:self.job.update(status='failed',error='Could not import a complete sliced print file from the SD card.')
            self.worker=threading.Thread(target=run,name='printwatch-sd-import',daemon=True);self.worker.start()
            return dict(self.job)

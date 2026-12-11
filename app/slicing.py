"""Explicit Bambu Studio handoff and a bounded, app-owned export inbox."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from app.print_files import MAX_PRINT_UPLOAD, atomic_json, file_sha256, metadata

STUDIO_APPS=(Path('/Applications/BambuStudio.app'),Path.home()/'Applications/BambuStudio.app')


def studio_app():
    return next((path for path in STUDIO_APPS if path.is_dir()),None) if sys.platform=='darwin' else None


def open_local(path, application=None):
    """Use macOS document opening, with no shell or user-provided executable."""
    if sys.platform!='darwin':raise ValueError('Bambu Studio opening is available on this Mac. Download the model to slice on another computer.')
    command=['/usr/bin/open']
    if application:command+=['-a',str(application)]
    try:
        result=subprocess.run([*command,str(path.resolve())],capture_output=True,timeout=15,check=False)
    except (OSError,subprocess.TimeoutExpired):raise RuntimeError('Could not open Bambu Studio or the export folder. Open the saved model from Bambu Studio manually.') from None
    if result.returncode:raise RuntimeError('macOS could not open the file. Check that Bambu Studio is installed.')


class SlicerJobs:
    def __init__(self,directory,library,presets):
        self.root=Path(directory);self.root.mkdir(parents=True,exist_ok=True,mode=0o700);self.root.chmod(0o700)
        self.library=library;self.presets=presets;self.lock=threading.RLock()
        self.stop_event=threading.Event();self.thread=None;self.observed={}

    def launch(self):
        if self.thread and self.thread.is_alive():return
        self.thread=threading.Thread(target=self._watch,name='printwatch-studio-inbox',daemon=True);self.thread.start()

    def close(self):
        self.stop_event.set()
        if self.thread:self.thread.join(timeout=3)

    def _watch(self):
        while not self.stop_event.wait(3):
            try:self.scan()
            except Exception:continue  # Each job retains its last usable state.

    def records(self):
        records=[]
        for path in self.root.glob('*/job.json'):
            try:
                job=json.loads(path.read_text())
                if job['id']==path.parent.name and re.fullmatch(r'[a-f0-9]{32}',job['id']):records.append(job)
            except (ValueError,OSError,KeyError):continue
        return sorted(records,key=lambda job:job['opened_at'],reverse=True)[:50]

    def get(self,identity):
        if not re.fullmatch(r'[a-f0-9]{32}',identity):raise ValueError('Unknown Studio handoff.')
        try:return json.loads((self.root/identity/'job.json').read_text())
        except (ValueError,OSError):raise ValueError('Open this model in Studio first.') from None

    def snapshot(self):
        with self.lock:
            jobs=[{key:value for key,value in job.items() if key!='seen'} for job in self.records()]
            return {'installed':bool(studio_app()),'jobs':jobs}

    def open(self,identity):
        app=studio_app()
        if not app:raise ValueError('Install Bambu Studio in Applications to open models from Printwatch.')
        with self.lock, self.library.lock:
            record=self.library.get(identity)
            if not record.get('needs_slicing'):raise ValueError('This file is already sliced. Select a model that needs slicing.')
            if file_sha256(self.library.path(record))!=record['sha256']:raise ValueError('The model changed since import. Import it again.')
            directory=self.root/identity;directory.mkdir(exist_ok=True,mode=0o700)
            output=directory/'exports';output.mkdir(exist_ok=True,mode=0o700)
            # Only app-owned copies are opened. Filenames never become CLI options.
            source=directory/('model.'+record['kind'])
            shutil.copyfile(self.library.path(record),source);source.chmod(0o600)
            selection=self.presets.selection()
            bundle=directory/'Printwatch-presets.bbscfg'
            if any(selection.values()):
                with bundle.open('wb') as stream:stream.write(self.presets.bundle(selection))
                bundle.chmod(0o600)
            elif bundle.exists():bundle.unlink()
            try:previous=self.get(identity)
            except ValueError:previous={}
            active=[job for job in self.records() if job.get('watching') and job['id']!=identity]
            if len(active)>=20:raise ValueError('There are 20 Studio export folders being watched. Stop an older handoff first.')
            job={'id':identity,'source_id':identity,'filename':record['filename'],'opened_at':time.time(),
                 'status':'awaiting_export','watching':True,'output_directory':str(output),'selection':selection,
                 'preset_bundle':str(bundle) if bundle.exists() else None,'imports':previous.get('imports',[]),
                 'seen':previous.get('seen',{}),'error':None}
            instructions='Printwatch → Bambu Studio\n\n'
            if bundle.exists():instructions+='In Studio: File → Import → Import Configs; select Printwatch-presets.bbscfg from this folder. Select the imported printer/process/filament presets before slicing. Studio supplies the built-in parent presets.\n\n'
            instructions+='Slice the plate, then use Export plate sliced file (or Export all sliced file) and save the .gcode.3mf inside the exports folder next to this note. Printwatch imports complete sliced files from that folder automatically. It never sends or starts them automatically.\n'
            note=directory/'READ ME.txt';note.write_text(instructions);note.chmod(0o600)
            atomic_json(directory/'job.json',job)
            try:open_local(source,app)
            except Exception:
                job.update(status='needs_attention',error='Studio could not be opened. Use Open export folder to open the model manually.')
                atomic_json(directory/'job.json',job)
                raise
            self.launch()
            return {key:value for key,value in job.items() if key!='seen'}

    def folder(self,identity):
        with self.lock:
            job=self.get(identity)
            # Open the parent to expose both presets and the exports subfolder.
            directory=self.root/job['id']
            open_local(directory)
            return {'message':'Opened the Studio handoff folder. Save sliced .gcode.3mf into its exports subfolder.'}

    def stop(self,identity):
        with self.lock:
            job=self.get(identity);job['watching']=False
            atomic_json(self.root/identity/'job.json',job)
            return {'message':'Stopped watching this export folder. Your files remain saved.'}

    def attach(self,source_id,result_id):
        """Associate a manually imported sliced result with its original model."""
        with self.lock,self.library.lock:
            source=self.library.get(source_id);record=self.library.get(result_id)
            if not source.get('needs_slicing') or record.get('needs_slicing'):raise ValueError('Choose a sliced result for an unsliced model.')
            record['source_id']=source_id;atomic_json(self.library.root/result_id/'record.json',record)
            try:job=self.get(source_id)
            except ValueError:return record
            if result_id not in job['imports']:job['imports'].append(result_id)
            job.update(status='imported',error=None)
            atomic_json(self.root/source_id/'job.json',job)
            return record

    def scan(self):
        with self.lock:
            for job in self.records():
                if not job.get('watching'):continue
                directory=self.root/job['id'];output=directory/'exports'
                if output.is_symlink() or not output.is_dir():continue
                for path in list(output.iterdir())[:50]:
                    if self.stop_event.is_set():return
                    if path.is_symlink() or not path.is_file() or path.suffix.lower()!='.3mf':continue
                    stat=path.stat();signature=f'{stat.st_size}:{stat.st_mtime_ns}'
                    key=(job['id'],path.name)
                    previous=self.observed.get(key);self.observed[key]=signature
                    if signature==job.get('seen',{}).get(path.name) or previous!=signature or time.time()-stat.st_mtime<3:continue
                    if not stat.st_size or stat.st_size>MAX_PRINT_UPLOAD:continue
                    identity=None
                    try:
                        # Check for a closed, sliced archive before copying anything.
                        metadata(path,path.name)
                        with self.library.lock:
                            identity,name,destination=self.library.reserve(path.name)
                            with path.open('rb') as src,destination.open('xb') as target:
                                destination.chmod(0o600);remaining=MAX_PRINT_UPLOAD
                                while chunk:=src.read(min(1024*1024,remaining+1)):
                                    remaining-=len(chunk)
                                    if remaining<0:raise ValueError('Sliced export is too large.')
                                    target.write(chunk)
                            current=path.stat()
                            if (stat.st_size,stat.st_mtime_ns)!=(current.st_size,current.st_mtime_ns):raise ValueError('The sliced export is still being written.')
                            record=self.library.finish(identity,name,destination)
                            if record.get('needs_slicing'):raise ValueError('Export the sliced plate, rather than an unsliced project.')
                            record['source_id']=job['source_id'];atomic_json(self.library.root/identity/'record.json',record)
                        job['imports'].append(identity)
                        job.setdefault('seen',{})[path.name]=signature
                        job.update(status='imported',error=None)
                    except (ValueError,RuntimeError,OSError):
                        if identity:shutil.rmtree(self.library.root/identity,ignore_errors=True)
                        job.update(status='needs_attention',error='Waiting for a complete sliced .gcode.3mf. Export the sliced plate again, or use Import sliced result.')
                        job.setdefault('seen',{})[path.name]=signature
                    atomic_json(directory/'job.json',job)

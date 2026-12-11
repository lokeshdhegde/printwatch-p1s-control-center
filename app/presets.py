"""Private, durable copies of Cloud slicer presets and Studio config bundles."""
from __future__ import annotations

import hashlib
import io
import json
import re
import threading
import time
import zipfile
from pathlib import Path

from app.print_files import atomic_json

CATEGORIES = ('printer', 'process', 'filament')
TYPES = {'printer':'machine', 'process':'process', 'filament':'filament'}
SETTING_KEYS = {'printer':'printer_settings_id', 'process':'print_settings_id', 'filament':'filament_settings_id'}


def studio_config(entry, payload):
    # Cloud values are already ConfigOption::serialize strings. Studio's JSON
    # loader accepts these directly (including quoted vectors and escaped G-code).
    values = {}
    for key, value in payload['setting'].items():
        if not isinstance(key,str) or not re.fullmatch(r'[A-Za-z0-9_]{1,100}',key):continue
        if key.startswith(('printhost_', 'print_host')):continue
        if isinstance(value,(str,list)):
            values[key] = value
        elif isinstance(value,(int,float,bool)):
            values[key] = str(int(value)) if isinstance(value,bool) else str(value)
    category = entry['category']
    version=entry['version'] if re.fullmatch(r'\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}',entry['version']) else '2.0.0.0'
    values.update(type=TYPES[category], name=entry['name'], version=version,
                  **{'from':'user', 'instantiation':'true'})
    # Use a distinct local ID so Studio imports this as a local preset.
    values[SETTING_KEYS[category]] = [entry['name']] if category=='filament' else entry['name']
    if payload.get('filament_id'):values['filament_id']=str(payload['filament_id'])[:100]
    return values


class PresetStore:
    def __init__(self, directory):
        self.root=Path(directory);self.root.mkdir(parents=True,exist_ok=True,mode=0o700);self.root.chmod(0o700)
        self.lock=threading.RLock()

    def records(self):
        records=[]
        for path in self.root.glob('*/record.json'):
            try:
                record=json.loads(path.read_text())
                if record.get('id')==path.parent.name:records.append(record)
            except (ValueError,OSError):continue
        return sorted(records,key=lambda r:(r['category'],r['name'].casefold()))

    def get(self, identity):
        if not isinstance(identity,str) or not re.fullmatch(r'[a-f0-9]{32}',identity):raise ValueError('Unknown imported preset.')
        try:return json.loads((self.root/identity/'record.json').read_text())
        except (ValueError,OSError):raise ValueError('Unknown imported preset.') from None

    def config(self, identity):
        record=self.get(identity)
        return json.loads((self.root/record['id']/'preset.json').read_text())

    def selection(self):
        try:values=json.loads((self.root/'selection.json').read_text())
        except (ValueError,OSError):values={}
        records={r['id']:r for r in self.records()}
        return {c:values.get(c) if values.get(c) in records and records[values[c]]['category']==c else None for c in CATEGORIES}

    def select(self, values):
        with self.lock:
            for category,identity in values.items():
                if category not in CATEGORIES or (identity is not None and self.get(identity)['category']!=category):raise ValueError('Choose a matching imported preset.')
            atomic_json(self.root/'selection.json',{**self.selection(),**values})
            return self.snapshot()

    def snapshot(self):
        with self.lock:return {'presets':self.records(),'selection':self.selection()}

    def import_cloud(self, cloud, identity):
        with self.lock, cloud.lock:
            imported=[]
            seen=set()
            def collect(setting_id, depth=0):
                if setting_id in seen:raise ValueError('This Cloud preset has circular inheritance.')
                if depth>=8:raise ValueError('This Cloud preset has too many parent presets.')
                seen.add(setting_id)
                entry,payload=cloud.slicer_preset(setting_id)
                inherits=payload['setting'].get('inherits','')
                parent_record=None
                if isinstance(inherits,str):
                    parent=next((p for p in cloud.slicer_presets() if p['name']==inherits and p['category']==entry['category'] and p['scope']=='user'),None)
                    if parent:parent_record=collect(parent['setting_id'],depth+1)
                owner=f'{cloud.region}:{cloud.username}:{setting_id}'
                local_id=hashlib.sha256(owner.encode()).hexdigest()[:32]
                if len(self.records())>=300 and not (self.root/local_id/'record.json').exists():raise ValueError('The local preset library has reached its 300-preset limit.')
                directory=self.root/local_id;directory.mkdir(exist_ok=True,mode=0o700)
                config=studio_config(entry,payload)
                record={**entry,'id':local_id,'imported_at':time.time(),'inherits':inherits if isinstance(inherits,str) else '',
                        'setting_count':len(payload['setting']),'parent_id':parent_record['id'] if parent_record else None}
                atomic_json(directory/'preset.json',config)
                atomic_json(directory/'record.json',record)
                imported.append(record)
                return record
            record=collect(identity)
            self.select({record['category']:record['id']})
            return {'imported':record,'dependencies':len(imported)-1,**self.snapshot()}

    def bundle(self, selection=None):
        with self.lock:
            selection=selection or self.selection()
            records={r['id']:r for r in self.records()}
            ordered=[];seen=set()
            def add(identity):
                if not identity or identity in seen:return
                record=records.get(identity)
                if not record:raise ValueError('An imported preset is missing. Import it again.')
                seen.add(identity)
                # Include imported user parents; system parents are supplied by Studio.
                if record.get('parent_id'):add(record['parent_id'])
                ordered.append(record)
            for category in CATEGORIES:
                identity=selection.get(category)
                if identity and self.get(identity)['category']!=category:raise ValueError('Choose a matching imported preset.')
                add(identity)
            if not ordered:raise ValueError('Import and select at least one Cloud preset first.')
            stream=io.BytesIO()
            with zipfile.ZipFile(stream,'w',zipfile.ZIP_DEFLATED) as archive:
                for index,record in enumerate(ordered):
                    archive.writestr(f'{index:02d}_{record["category"]}_{record["id"]}.json',json.dumps(self.config(record['id']),ensure_ascii=False,indent=2))
            return stream.getvalue()

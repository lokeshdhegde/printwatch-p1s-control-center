"""Offline Bambu code decoding and persistent fault incidents; no printer commands."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path

import httpx

from app.config import ROOT
from app.print_files import atomic_json

CATALOG_URL='https://e.bambulab.com/query.php?lang=en&d=01P'
LEVELS={1:'fatal',2:'error',3:'warning',4:'info'}
PRINT_INFO={'0500400E','0300400C','03008001'}  # Cancelled/user pause, not hardware faults.
MODULES={'03':'Motion / heaters','05':'Mainboard','07':'AMS','08':'Toolhead','0C':'Camera / vision','18':'AMS'}


def uint32(value):
    if isinstance(value,bool):return None
    if isinstance(value,int):return value if 0<=value<=0xFFFFFFFF else None
    if isinstance(value,str):
        try:
            number=int(value,16 if value.lower().startswith('0x') or re.search('[a-fA-F]',value) else 10)
            return number if 0<=number<=0xFFFFFFFF else None
        except ValueError:pass
    return None


def normalize_code(value):
    if not isinstance(value,str):raise ValueError('Enter an 8-digit print code or a 16-digit HMS code.')
    code=re.sub(r'^HMS[_ -]*(?:ERR[_ -]*|WARN[_ -]*)?','',value.strip(),flags=re.I)
    code=re.sub(r'^0x','',code,flags=re.I)
    code=re.sub(r'[-_\s]','',code).upper()
    if not re.fullmatch(r'(?:[0-9A-F]{8}|[0-9A-F]{16})',code):raise ValueError('Use the complete 8-digit print code or 16-digit HMS code, such as 0300-4000 or HMS_0300-0300-0001-0001.')
    return code


class ErrorCatalog:
    def __init__(self,directory):
        self.path=Path(directory)/'bambu_catalog.json';self.lock=threading.RLock()
        bundled=ROOT/'app/catalogs/bambu_errors_en.json'
        self.data=json.loads(bundled.read_text())
        if self.path.exists():
            try:self.data=self.validate(json.loads(self.path.read_text()))
            except (ValueError,OSError,KeyError):pass

    @staticmethod
    def validate(data):
        if not isinstance(data,dict):raise ValueError('Invalid Bambu catalog.')
        for group,width in [('device_hms',16),('device_error',8)]:
            rows=data.get(group)
            if not isinstance(rows,dict) or not 1<=len(rows)<=20000:raise ValueError('Invalid Bambu error table.')
            if any(not re.fullmatch('[0-9A-F]{'+str(width)+'}',k) or not isinstance(v,str) or len(v)>12000 for k,v in rows.items()):raise ValueError('Invalid Bambu error entry.')
        return data

    def status(self):
        with self.lock:return {'version':self.data['version'],'source':CATALOG_URL,'language':'en','device_type':'01P',
                              'print_codes':len(self.data['device_error']),'hms_codes':len(self.data['device_hms'])}

    def lookup(self,value):
        code=normalize_code(value);hms=len(code)==16
        group='device_hms' if hms else 'device_error'
        with self.lock:description=self.data[group].get(code)
        severity=LEVELS.get(int(code[8:12],16),'warning') if hms else 'info' if code in PRINT_INFO else 'error'
        display='-'.join(code[i:i+4] for i in range(0,len(code),4))
        return {'key':group+':'+code,'code':('HMS_' if hms else '')+display,'raw_code':code,
                'source':'printer','category':'HMS' if hms else 'Print error','severity':severity,'known':description is not None,
                'title':description.split('\n')[0][:150] if description else 'Unrecognized Bambu diagnostic code',
                'message':description or 'This code is not in the installed English catalog. Open Bambu’s code lookup for the current official explanation; no meaning has been guessed.',
                'module':MODULES.get(code[:2],'Printer'),
                'guide_url':f'https://e.bambulab.com/index.php?e={code}&s={group}&lang=en',
                'wiki_url':('https://wiki.bambulab.com/en/x1/troubleshooting/hmscode/'+'_'.join(code[i:i+4] for i in range(0,16,4))) if hms else None}

    def decode(self,health):
        rows=[];value=uint32(health.get('print_error'))
        if value:rows.append(self.lookup(f'{value:08X}'))
        for item in health.get('hms',[])[:100]:
            if not isinstance(item,dict):continue
            attr,code=uint32(item.get('attr')),uint32(item.get('code'))
            if attr is not None and code is not None and (attr or code):rows.append(self.lookup(f'{attr:08X}{code:08X}'))
        return list({row['key']:row for row in rows}.values())

    def search(self,query):
        query=query.strip();needle=re.sub(r'[-_\s]','',query).upper().removeprefix('HMS')
        matches=[]
        with self.lock:
            for group in ['device_error','device_hms']:
                for code,message in self.data[group].items():
                    if needle in code or query.lower() in message.lower():matches.append(code)
        return {'total':len(matches),'results':[self.lookup(code) for code in matches[:60]],'catalog':self.status()}

    def refresh(self):
        try:
            with httpx.Client(timeout=20,follow_redirects=False,trust_env=False) as client:
                with client.stream('GET',CATALOG_URL) as response:
                    response.raise_for_status();raw=bytearray()
                    for part in response.iter_bytes():
                        raw.extend(part)
                        if len(raw)>8*1024*1024:raise ValueError('Bambu catalog exceeds the size limit.')
            data=json.loads(raw)
            if data.get('result')!=0:raise ValueError('Bambu did not return an error catalog.')
            converted={'version':str(data['ver']),'source':CATALOG_URL,'device_type':'01P','language':'en',
                       **{group:{r['ecode'].upper():r['intro'] for r in data['data'][group]['en']} for group in ['device_error','device_hms']}}
            self.validate(converted)
        except (httpx.HTTPError,KeyError,TypeError,ValueError):raise RuntimeError('Could not refresh the official Bambu catalog. The existing offline descriptions remain available.') from None
        with self.lock:atomic_json(self.path,converted);self.data=converted
        return self.status()


class ErrorCenter:
    def __init__(self,directory):
        root=Path(directory);root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.catalog=ErrorCatalog(root);self.lock=threading.RLock();self.stop_event=threading.Event();self.worker=None;self.warning=None
        self.db=sqlite3.connect(root/'errors.sqlite3',check_same_thread=False)
        (root/'errors.sqlite3').chmod(0o600)
        self.db.execute('''CREATE TABLE IF NOT EXISTS incidents
            (id TEXT PRIMARY KEY, scope TEXT, issue_key TEXT, source TEXT, first_seen REAL, last_seen REAL,
             resolved_at REAL, acknowledged_at REAL, event_id TEXT UNIQUE, data TEXT)''')
        self.db.execute('CREATE INDEX IF NOT EXISTS incident_current ON incidents(scope,source,resolved_at)')
        self.db.commit()

    @staticmethod
    def scope(serial):return hashlib.sha256(str(serial or 'unspecified').encode()).hexdigest()[:24]

    def launch(self,collect):
        if self.worker and self.worker.is_alive():return
        def run():
            while not self.stop_event.is_set():
                try:collect();self.warning=None
                except Exception:self.warning='Error collection needs attention. Existing incident history remains available.'
                self.stop_event.wait(2)
        self.worker=threading.Thread(target=run,name='printwatch-errors',daemon=True);self.worker.start()

    def sync(self,scope,source,issues,*,fresh,clear_prefixes=None):
        if not fresh:return
        now=time.time();current={i['key']:i for i in issues}
        with self.lock:
            active=self.db.execute('SELECT id,issue_key,last_seen,data FROM incidents WHERE scope=? AND source=? AND resolved_at IS NULL',(scope,source)).fetchall()
            existing={r[1]:r for r in active}
            for key,issue in current.items():
                data=json.dumps(issue)
                if key not in existing:
                    self.db.execute('INSERT INTO incidents VALUES(?,?,?,?,?,?,NULL,NULL,NULL,?)',(uuid.uuid4().hex,scope,key,source,now,now,data))
                elif now-existing[key][2]>=5 or data!=existing[key][3]:
                    self.db.execute('UPDATE incidents SET last_seen=?,data=? WHERE id=?',(now,data,existing[key][0]))
            for key,row in existing.items():
                if key not in current and (clear_prefixes is None or any(key.startswith(p) for p in clear_prefixes)):
                    self.db.execute('UPDATE incidents SET resolved_at=? WHERE id=?',(now,row[0]))
            self._prune();self.db.commit()

    def _prune(self):
        self.db.execute('DELETE FROM incidents WHERE id IN (SELECT id FROM incidents WHERE resolved_at IS NOT NULL ORDER BY first_seen DESC LIMIT -1 OFFSET 500)')

    def observe_printer(self,printer,serial):
        health=printer.get('telemetry',{}).get('health',{})
        meta=printer.get('report_meta')
        if meta is not None:
            # Merged status is useful for display, but old/absent fields must
            # neither create fresh incidents nor clear an unresolved incident.
            health=dict(health)
            for field in ('hms','print_error'):
                age=meta.get('field_ages',{}).get(field)
                current=type(age) in {int,float} and 0<=age<90
                health[field+'_reported']=bool(health.get(field+'_reported') and current)
                if not health[field+'_reported']:health.pop(field,None)
            health['reported']=health.get('hms_reported') or health.get('print_error_reported')
        prefixes=[]
        if health.get('hms_reported',False):prefixes.append('device_hms:')
        if health.get('print_error_reported',False):prefixes.append('device_error:')
        issues=self.catalog.decode(health)
        if meta is not None:
            for issue in issues:
                field='hms' if issue['key'].startswith('device_hms:') else 'print_error'
                issue['report_evidence']={'session':meta.get('session'),'field':field,
                    'revision':meta.get('field_revisions',{}).get(field)}
        self.sync(self.scope(serial),'printer',issues,fresh=bool(printer.get('fresh') and health.get('reported')),clear_prefixes=prefixes)

    def record_event(self,event):
        kind=event.get('kind')
        if kind not in {'error','warning','detection'}:return
        at=event.get('at',time.time());event_id=event['id']
        data={'key':'event:'+event_id,'source':'detection' if kind=='detection' else 'app','category':'Detection alert' if kind=='detection' else 'Application event',
              'code':None,'severity':'error' if kind=='error' else 'warning','known':True,'title':event['title'],'message':event.get('detail',''),
              'guide_url':None,'wiki_url':None,'recorded_event':True}
        with self.lock:
            self.db.execute('INSERT OR IGNORE INTO incidents VALUES(?,?,?,?,?,?,?,NULL,?,?)',
                            (uuid.uuid4().hex,'workspace',data['key'],data['source'],at,at,at,event_id,json.dumps(data)))
            self._prune();self.db.commit()

    def list(self,scope):
        with self.lock:
            rows=self.db.execute('SELECT id,first_seen,last_seen,resolved_at,acknowledged_at,data,scope FROM incidents ORDER BY (resolved_at IS NULL) DESC,first_seen DESC LIMIT 700').fetchall()
        result=[]
        for row in rows:
            data=json.loads(row[5]);current=row[6] in {scope,'workspace'}
            result.append({**data,'id':row[0],'first_seen':row[1],'last_seen':row[2],'resolved_at':row[3],'acknowledged_at':row[4],
                           'active':row[3] is None and current,'current_printer':current,'other_printer':not current})
        return result

    def snapshot(self,printer,serial):
        rows=self.list(self.scope(serial));active=[r for r in rows if r['active']]
        alerts=[r for r in rows if not r['acknowledged_at'] and r['severity']!='info']
        return {'incidents':rows,'active_count':sum(r['severity']!='info' for r in active),'unacknowledged_count':len(alerts),
                'printer_fresh':bool(printer.get('fresh')),'catalog':self.catalog.status(),'warning':self.warning}

    def summary(self,printer,serial):
        full=self.snapshot(printer,serial)
        return {k:full[k] for k in ['active_count','unacknowledged_count','printer_fresh','warning']} | {'active':[r for r in full['incidents'] if r['active']][:30]}

    def acknowledge(self,identity=None):
        if identity is not None and not re.fullmatch('[a-f0-9]{32}',identity):raise ValueError('Unknown incident.')
        with self.lock:
            if identity:
                changed=self.db.execute('UPDATE incidents SET acknowledged_at=? WHERE id=? AND acknowledged_at IS NULL',(time.time(),identity)).rowcount
                if not changed and not self.db.execute('SELECT 1 FROM incidents WHERE id=?',(identity,)).fetchone():raise ValueError('Unknown incident.')
            else:self.db.execute('UPDATE incidents SET acknowledged_at=? WHERE acknowledged_at IS NULL',(time.time(),))
            self.db.commit()
        return {'acknowledged':True,'message':'Notification acknowledged locally. This does not clear the printer fault or resume a print.'}

    def close(self):
        self.stop_event.set()
        if self.worker:self.worker.join(timeout=5)
        with self.lock:self.db.close()

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid

from app.config import DATA, prepare_data


class Store:
    def __init__(self):
        prepare_data()
        self.lock = threading.Lock()
        self.on_event = None
        self.sanitize = None
        self.db = sqlite3.connect(DATA / "events.sqlite3", check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, at REAL, kind TEXT, title TEXT, detail TEXT, image TEXT, payload TEXT)")
        columns={row[1] for row in self.db.execute('PRAGMA table_info(events)')}
        for name in ['source','outcome']:
            if name not in columns:self.db.execute(f"ALTER TABLE events ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
        self.db.execute("""UPDATE events SET source=CASE
            WHEN kind='detection' OR title IN ('Auto-pause confirmed','Auto-pause could not be confirmed') THEN 'detection'
            WHEN title LIKE 'Bed-clear guard%' THEN 'bed_guard'
            WHEN title LIKE 'Power-recovery%' THEN 'power_recovery'
            WHEN title LIKE 'Manual %' THEN 'manual' ELSE 'app' END WHERE source=''""")
        self.db.execute('CREATE INDEX IF NOT EXISTS events_time ON events(at DESC,id)')
        self.db.commit()

    def add(self, kind, title, detail="", image=None, payload=None):
        safe=self._safe({'kind':kind,'title':title,'detail':detail,'payload':payload or {}})
        kind,title,detail,payload=safe['kind'],safe['title'],safe['detail'],safe['payload']
        history=payload.get('history',{}) if isinstance(payload,dict) else {}
        event_id = uuid.uuid4().hex
        at=time.time()
        filename = event_id + ".jpg" if image else None
        if image:
            (DATA / "images" / filename).write_bytes(image)
        with self.lock:
            self.db.execute("INSERT INTO events (id,at,kind,title,detail,image,payload,source,outcome) VALUES (?,?,?,?,?,?,?,?,?)",
                            (event_id, at, kind, title, detail, filename, json.dumps(payload),history.get('source','app'),history.get('outcome','')))
            self.db.commit()
        if self.on_event:
            try:self.on_event({'id':event_id,'at':at,'kind':kind,'title':title,'detail':detail})
            except Exception:pass
        return event_id

    def _safe(self,value):
        return self.sanitize(value) if self.sanitize else value

    def _row(self,r):
        safe=self._safe({'kind':r[2],'title':r[3],'detail':r[4],'payload':json.loads(r[6])})
        return {'id':r[0],'at':r[1],**safe,'source':r[7] or 'app','outcome':r[8] or None,'image_url':f'/api/images/{r[5]}' if r[5] else None}

    def list(self, limit=250):
        with self.lock:
            rows = self.db.execute("SELECT * FROM events ORDER BY at DESC,id DESC LIMIT ?", (-1 if limit is None else limit,)).fetchall()
        return [self._row(row) for row in rows]

    def history(self,*,limit=50,offset=0,category='all',source='all',outcome='all',search='',since=None,until=None):
        clauses=[];params=[]
        if category=='automation':clauses.append("source IN ('detection','bed_guard','power_recovery','lighting')")
        elif category=='action':clauses.append("kind IN ('action','error')")
        elif category!='all':clauses.append('kind=?');params.append(category)
        if source!='all':clauses.append('source=?');params.append(source)
        if outcome!='all':clauses.append('outcome=?');params.append(outcome)
        if since is not None:clauses.append('at>=?');params.append(since)
        if until is not None:clauses.append('at<?');params.append(until)
        if search:
            value='%'+search.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
            clauses.append("(title LIKE ? ESCAPE '\\' OR detail LIKE ? ESCAPE '\\' OR payload LIKE ? ESCAPE '\\')");params.extend([value]*3)
        where=' WHERE '+' AND '.join(clauses) if clauses else ''
        with self.lock:
            total=self.db.execute('SELECT COUNT(*) FROM events'+where,params).fetchone()[0]
            rows=self.db.execute('SELECT * FROM events'+where+' ORDER BY at DESC,id DESC LIMIT ? OFFSET ?',[*params,limit,offset]).fetchall()
        return {'items':[self._row(row) for row in rows],'total':total,'offset':offset,'limit':limit}

    def close(self):
        with self.lock:
            self.db.close()

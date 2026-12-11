"""Persist completed prints reported by the printer over MQTT."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import PurePosixPath
import re
import sqlite3
import threading
import time
from urllib.parse import unquote, urlsplit
import uuid

from app.power_recovery import specific_name
from app.print_files import PLATE, safe_name, sd_print_path
from app.telemetry import integer


ACTIVE = {'PREPARE', 'SLICING', 'RUNNING', 'PAUSE'}
IDENTITY_FIELDS = ('task_id', 'subtask_id', 'job_id')
JOB_FIELDS = frozenset({'gcode_state', 'mc_percent', 'subtask_name', 'gcode_file', *IDENTITY_FIELDS})


def _printer_key(serial):
    return hashlib.sha256(serial.encode()).hexdigest()


def _reported_path(value):
    """Recognize an explicit SD path rather than choosing between root and cache."""
    if not isinstance(value, str):
        return None
    if value.startswith('ftp:///'):
        parsed = urlsplit(value)
        if parsed.query or parsed.fragment:
            return None
        value = unquote(parsed.path)
    if not value.startswith('/') or value.lower().startswith('/metadata/'):
        return None
    try:
        return sd_print_path(value)
    except ValueError:
        return None


def _filename(value):
    if not isinstance(value, str) or not specific_name(value) or '://' in value:
        return None
    try:
        return safe_name(value) or None
    except ValueError:
        return None


def _details(report):
    gcode = report.get('gcode_file')
    path = _reported_path(gcode)
    title = _filename(report.get('subtask_name'))
    plate = PLATE.fullmatch(gcode.lstrip('/')) if isinstance(gcode, str) else None
    identities = {}
    for key in IDENTITY_FIELDS:
        value = report.get(key)
        if type(value) in {str, int} and value not in {'', '0', 0, '-1', -1}:
            identities[key] = hashlib.sha256(str(value).encode()).hexdigest()
    return {
        'filename': title or (PurePosixPath(path).name if path else _filename(gcode)),
        'name_key': specific_name(title) if title else None,
        'sd_path': path,
        'plate': int(plate[1]) if plate else None,
        'identities': identities,
    }


def _identity_match(job, details):
    shared_ids = job['identities'].keys() & details['identities'].keys()
    if any(job['identities'][key] != details['identities'][key] for key in shared_ids):
        return False
    if job['sd_path'] and details['sd_path']:
        return job['sd_path'] == details['sd_path']
    if shared_ids:
        return True
    if job['name_key'] and details['name_key']:
        return job['name_key'] == details['name_key']
    return None


@dataclass
class Observation:
    session: str
    job: dict | None
    requires_identity: bool
    state: str | None = None
    state_at: float = 0
    progress: int | None = None


class PrintHistory:
    def __init__(self, path):
        self.lock = threading.Lock()
        self.observations = {}
        self.starts = {}
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS pending (printer TEXT PRIMARY KEY, job TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS completed (
                id TEXT PRIMARY KEY, printer TEXT NOT NULL, at REAL NOT NULL, job TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS completed_at ON completed (at DESC, id DESC);
        ''')

    def _observation(self, key, session):
        current = self.observations.get(key)
        if current and current.session == session:
            return current
        row = self.db.execute('SELECT job FROM pending WHERE printer=?', (key,)).fetchone()
        job = json.loads(row[0]) if row else None
        current = Observation(session, job, job is not None)
        self.observations[key] = current
        return current

    def _save_pending(self, key, job):
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO pending VALUES (?, ?)', (key, json.dumps(job)))

    def _clear_pending(self, key, current):
        if current.job is not None:
            with self.db:
                self.db.execute('DELETE FROM pending WHERE printer=?', (key,))
        current.job = None
        current.requires_identity = False
        current.progress = None

    def remember_start(self, serial, record, plate, path, requested_at):
        """Link a confirmed app start to the matching status report, in either order."""
        key = _printer_key(serial)
        path = _reported_path(path)
        if not path:
            return
        source = {
            'file_id': record['id'],
            'file_sha256': record['sha256'],
            'filename': record['filename'],
            'plate': plate['number'],
            'sd_path': path,
            'weight_g': plate.get('weight_g'),
            'material': ', '.join(dict.fromkeys(m['type'] for m in plate.get('materials', []) if m.get('type'))) or None,
            'requested_at': requested_at,
        }
        with self.lock:
            self.starts[key] = source
            current = self.observations.get(key)
            if current and current.job and current.state in ACTIVE:
                if self._attach_start(key, current.job, time.time()):
                    self._save_pending(key, current.job)

    def active_source(self, serial, session, details):
        """Use only an app start correlated with the active connection's job."""
        with self.lock:
            current = self.observations.get(_printer_key(serial))
            if not current or current.session != session or current.requires_identity or current.state not in ACTIVE:
                return None
            job = current.job
            if not job or not job.get('file_id') or _identity_match(job, details) is not True:
                return None
            if details['plate'] is not None and details['plate'] != job['plate']:
                return None
            return {key: job[key] for key in ('file_id', 'file_sha256', 'plate', 'sd_path')}

    def active_job_id(self, serial, session, details):
        with self.lock:
            current = self.observations.get(_printer_key(serial))
            if not current or current.session != session or current.requires_identity or current.state not in ACTIVE:
                return None
            if current.job and _identity_match(current.job, details) is True:
                return current.job['id']
            return None

    def _attach_start(self, key, job, at):
        source = self.starts.get(key)
        if not source:
            return False
        requested = source['requested_at']
        if at - requested > 45:
            self.starts.pop(key, None)
            return False
        if job['first_seen'] < requested:
            return False
        if job['sd_path']:
            matches = job['sd_path'] == source['sd_path']
        else:
            matches = job['filename'] == source['filename']
        if not matches or (job['plate'] and job['plate'] != source['plate']):
            return False
        self.starts.pop(key, None)
        job.update({field: value for field, value in source.items() if field != 'requested_at'})
        return True

    def observe(self, serial, session, report, *, at=None):
        """Consume fresh status deltas without carrying file metadata across jobs."""
        if not serial or not JOB_FIELDS.intersection(report):
            return
        at = time.time() if at is None else at
        key = _printer_key(serial)
        details = _details(report)
        with self.lock:
            current = self._observation(key, session)
            previous = current.state
            if 'gcode_state' in report:
                current.state = report['gcode_state']
                current.state_at = at
            state = current.state
            if state in {'IDLE', 'FAILED'}:
                self._clear_pending(key, current)
                return
            if state not in ACTIVE and state != 'FINISH':
                return
            if at - current.state_at > 120:
                return
            identity_match = _identity_match(current.job, details) if current.job else None
            new_job = False
            if state in ACTIVE:
                if not current.job or previous == 'FINISH' or identity_match is False:
                    current.job = {
                        'id': uuid.uuid4().hex, 'first_seen': at, 'started_at': None,
                        'filename': None, 'name_key': None, 'sd_path': None, 'plate': None, 'identities': {},
                    }
                    current.progress = None
                    current.requires_identity = False
                    new_job = True
                elif current.requires_identity:
                    # A running job can resume logging on a new connection. A
                    # gap removes the basis for an observed full-job duration.
                    current.job['started_at'] = None
                    if identity_match is True:
                        current.requires_identity = False
                if (new_job and
                        (state in {'PREPARE', 'SLICING'} or
                         (state == 'RUNNING' and integer(report.get('mc_percent'), 0, 100) == 0))):
                    current.job['started_at'] = at
            elif not current.job:
                return
            elif identity_match is False:
                self._clear_pending(key, current)
                return
            if 'mc_percent' in report and state in {'RUNNING', 'PAUSE', 'FINISH'}:
                current.progress = integer(report['mc_percent'], 0, 100)
            if current.requires_identity and identity_match is True:
                current.requires_identity = False
                current.job['started_at'] = None
            if current.requires_identity:
                return
            job = current.job
            before = dict(job)
            for field in ('name_key', 'sd_path', 'plate'):
                if details[field] is not None:
                    job[field] = details[field]
            if details['filename'] and (job['filename'] is None or details['name_key']):
                job['filename'] = details['filename']
            job['identities'] = {**job['identities'], **details['identities']}
            if state in ACTIVE:
                self._attach_start(key, job, at)
            if state == 'FINISH' and current.progress == 100 and job['filename']:
                self._complete(key, current, at)
            elif new_job or job != before:
                self._save_pending(key, job)

    def _complete(self, key, current, at):
        job = current.job
        started = job['started_at']
        row = {
            'filename': job['filename'],
            'duration_seconds': max(0, int(at - started)) if started is not None else None,
            'weight_g': job.get('weight_g'),
            'material': job.get('material'),
            'plate': job['plate'],
            'file_id': job.get('file_id'),
            'file_sha256': job.get('file_sha256'),
            'sd_path': job['sd_path'],
        }
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO completed VALUES (?, ?, ?, ?)',
                            (job['id'], key, at, json.dumps(row)))
            self.db.execute('DELETE FROM pending WHERE printer=?', (key,))
        current.job = None
        current.progress = None

    def history(self, serial, library, *, limit=50, offset=0):
        key = _printer_key(serial)
        with self.lock:
            total = self.db.execute('SELECT count(*) FROM completed').fetchone()[0]
            rows = self.db.execute('SELECT id, printer, at, job FROM completed ORDER BY at DESC, id DESC LIMIT ? OFFSET ?',
                                   (limit, offset)).fetchall()
        files = [record for record in library.snapshot()['files']
                 if not record.get('needs_slicing') and library.path(record).is_file()]
        items = []
        for identity, printer, at, payload in rows:
            job = json.loads(payload)
            original = job.pop('file_id')
            digest = job.pop('file_sha256')
            file_id = next((record['id'] for record in files
                            if record['id'] == original and record.get('sha256') == digest), None)
            path = job['sd_path'] if key == printer else None
            if file_id is None and path:
                staged = [record for record in files if self._matches_stage(record, serial, path, at)]
                if len(staged) == 1:
                    file_id = staged[0]['id']
            items.append({**job, 'id': identity, 'completed_at': at, 'sd_path': path, 'file_id': file_id})
        return {'items': items, 'total': total, 'limit': limit, 'offset': offset}

    @staticmethod
    def _matches_stage(record, serial, path, completed_at):
        stage = record.get('staged') or {}
        return (stage.get('serial') == serial and stage.get('path') == path and
                type(stage.get('at')) in {int, float} and stage['at'] <= completed_at)

    def close(self):
        with self.lock:
            self.db.close()

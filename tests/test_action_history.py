import json
import sqlite3
from types import SimpleNamespace

from app.store import Store


def test_history_survives_more_than_250_events_and_reopening(client,monkeypatch):
    monitor=client.app.state.monitor
    baseline=monitor.store.history()['total']
    first=monitor.store.add('system','First retained entry','History must not expire at 250 rows.')
    for index in range(260):monitor.store.add('system',f'Entry {index}')
    page=monitor.store.history(limit=10,offset=260)
    assert page['total']==baseline+261
    assert first in [row['id'] for row in page['items']]
    restored=Store()
    try:assert restored.history()['total']==baseline+261
    finally:restored.close()


def test_history_filters_dates_search_outcomes_and_export_are_read_only(client,headers,monkeypatch):
    monitor=client.app.state.monitor
    monkeypatch.setattr(monitor.printer,'command',lambda *a,**k:(_ for _ in ()).throw(AssertionError('History cannot command a printer')))
    clock=SimpleNamespace(now=1000.)
    monkeypatch.setattr('app.store.time',SimpleNamespace(time=lambda:clock.now))
    for source,outcome,title in [('detection','confirmed','Spaghetti on bracket'),('bed_guard','blocked','Bed occupied'),('manual','requested','Manual pause')]:
        payload=monitor.history_context(source,'pause',title,outcome=outcome)
        monitor.store.add('action',title,title,payload=payload);clock.now+=10
    page=client.get('/api/events/history',params={'category':'automation','source':'detection','outcome':'confirmed','search':'bracket','since':999,'until':1001}).json()
    assert page['total']==1 and page['items'][0]['title']=='Spaghetti on bracket'
    assert client.get('/api/events/history',params={'search':"%' OR 1=1 --"}).json()['total']==0
    assert client.get('/api/events/history',params={'limit':1,'offset':1}).json()['items'][0]['title']=='Bed occupied'
    assert client.get('/api/events/history?limit=101').status_code==422
    assert client.get('/api/events/history?offset=-1').status_code==422
    assert len(client.get('/api/events/export').json())==3


def test_new_history_excludes_credentials_on_disk_and_legacy_read_export(client):
    monitor=client.app.state.monitor
    monitor.settings.printer.access_code='HIDDEN12'
    monitor.gemini.saved['api_key']='API-PRIVATE-HISTORY-KEY'
    monitor.store.add('error','Secret-safe event','HIDDEN12 API-PRIVATE-HISTORY-KEY /Users/private/person/file',
                      payload={'access_code':'HIDDEN12','api_key':'API-PRIVATE-HISTORY-KEY'})
    raw=monitor.store.db.execute('SELECT detail,payload FROM events').fetchall()
    assert 'HIDDEN12' not in json.dumps(raw) and 'API-PRIVATE' not in json.dumps(raw)
    monitor.store.db.execute("INSERT INTO events (id,at,kind,title,detail,payload) VALUES ('old',1,'error','Older entry',?,'{}')",('HIDDEN12 API-PRIVATE-HISTORY-KEY',))
    monitor.store.db.commit()
    for path in ['/api/events','/api/events/history','/api/events/export']:
        text=client.get(path).text
        assert 'HIDDEN12' not in text and 'API-PRIVATE' not in text and '/Users/private' not in text


def test_legacy_database_is_migrated_without_losing_existing_messages(tmp_path,monkeypatch):
    import app.config as config
    import app.store as store_module
    monkeypatch.setattr(config,'DATA',tmp_path);monkeypatch.setattr(store_module,'DATA',tmp_path)
    db=sqlite3.connect(tmp_path/'events.sqlite3')
    db.execute('CREATE TABLE events (id TEXT PRIMARY KEY,at REAL,kind TEXT,title TEXT,detail TEXT,image TEXT,payload TEXT)')
    db.execute("INSERT INTO events VALUES ('legacy',1,'action','Auto-pause confirmed','Printer confirmed PAUSE.',NULL,'{}')");db.commit();db.close()
    store=Store()
    try:
        row=store.history(category='automation')['items'][0]
        assert row['id']=='legacy' and row['detail']=='Printer confirmed PAUSE.' and row['payload']=={}
        store.add('system','New entry');assert store.history()['total']==2
    finally:store.close()


def test_history_write_failure_is_reported_without_raising_into_automatic_control(client,monkeypatch):
    monitor=client.app.state.monitor
    monkeypatch.setattr(monitor.store,'add',lambda *a,**k:(_ for _ in ()).throw(OSError('disk full')))
    assert monitor.record_history('action','Pause requested') is None
    assert 'could not be saved' in monitor.history_warning


def test_command_history_records_reported_heaters_and_freshness(client):
    monitor=client.app.state.monitor
    state={'fresh':True,'state':'PAUSE','nozzle_temp':75,'nozzle_target':0,'bed_temp':30,'bed_target':0,
           'report_meta':{'field_ages':{'nozzle_temper':1,'nozzle_target_temper':2}}}
    payload=monitor.history_context('manual','resume','Test with synthetic temperature data.',printer=state)
    monitor.record_history('action','Synthetic resume evidence',payload=payload)
    entry=client.get('/api/events/history').json()['items'][0]['payload']['history']
    assert entry['print']['nozzle_temp']==75 and entry['print']['nozzle_target']==0
    assert entry['temperature_field_ages']['nozzle_target_temper']==2
    assert entry['temperature_field_ages']['bed_target_temper'] is None


def test_recovery_history_keeps_fault_codes_and_report_provenance_without_raw_mqtt(client):
    monitor=client.app.state.monitor
    state={'fresh':True,'state':'PAUSE','telemetry':{'health':{
        'print_error':0x03008007,'hms':[{'attr':0x05000300,'code':0x00010002,'access_code':'PRIVATE'}],
        'token':'PRIVATE'},'reported':{'access_code':'PRIVATE'}},
        'report_meta':{'session':'boot-2','field_ages':{'hms':1,'print_error':2},
                       'field_revisions':{'hms':8,'print_error':7}}}
    payload=monitor.history_context('power_recovery','recovery','Waiting for HMS to clear.',printer=state)
    evidence=payload['history']['printer_health']
    assert evidence=={'print_error':0x03008007,'hms':[{'attr':0x05000300,'code':0x00010002}],
                     'session':'boot-2','field_ages':{'hms':1,'print_error':2},
                     'field_revisions':{'hms':8,'print_error':7}}
    assert 'PRIVATE' not in json.dumps(payload)

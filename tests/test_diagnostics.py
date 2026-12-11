import json
import time
from types import SimpleNamespace

import httpx
import pytest

from app.diagnostics import ErrorCatalog, ErrorCenter
from app.telemetry import build_telemetry


def printer(hms=None,print_error=0,fresh=True):
    return {'fresh':fresh,'telemetry':build_telemetry({'hms':hms or [],'print_error':print_error})}


def fan():return {'attr':0x03000300,'code':0x00010001}


def test_stale_health_cannot_create_or_clear_incidents(tmp_path):
    center=ErrorCenter(tmp_path)
    state=printer([fan()])
    state['report_meta']={'session':'new','field_ages':{'hms':100,'print_error':0},'field_revisions':{}}
    center.observe_printer(state,'TEST')
    assert center.list(center.scope('TEST'))==[]
    state['report_meta']['field_ages']['hms']=0
    center.observe_printer(state,'TEST')
    incident=center.list(center.scope('TEST'))[0]
    assert incident['active']
    state['telemetry']['health']['hms']=[]
    state['report_meta']['field_ages']['hms']=100
    center.observe_printer(state,'TEST')
    assert center.list(center.scope('TEST'))[0]['active']
    state['report_meta']['field_ages']['hms']=0
    center.observe_printer(state,'TEST')
    assert not center.list(center.scope('TEST'))[0]['active']


def test_official_catalog_and_full_hms_code_not_code_half_alone(tmp_path):
    catalog=ErrorCatalog(tmp_path)
    decoded=catalog.decode(printer([fan()])['telemetry']['health'])
    assert len(decoded)==1
    item=decoded[0]
    assert item['code']=='HMS_0300-0300-0001-0001'
    assert item['severity']=='fatal' and item['known']
    assert 'fan' in item['message'].lower()
    assert 'e=0300030000010001' in item['guide_url']
    assert 's=device_hms' in item['guide_url'] and 'd=' not in item['guide_url']
    assert item['wiki_url'].endswith('0300_0300_0001_0001')
    assert catalog.status()['hms_codes']>1900
    assert catalog.status()['print_codes']>450


def test_print_codes_use_separate_official_table_and_cancel_is_informational(tmp_path):
    catalog=ErrorCatalog(tmp_path)
    item=catalog.lookup('0300-4000')
    assert 'homing' in item['message'].lower() and item['known']
    assert 's=device_error' in item['guide_url']
    assert catalog.lookup('0500-400E')['severity']=='info'
    assert catalog.lookup('0300-8001')['severity']=='info'


def test_unknown_codes_and_bad_data_are_not_guessed(tmp_path):
    catalog=ErrorCatalog(tmp_path)
    item=catalog.lookup('HMS_FFFF-FFFF-0002-FFFF')
    assert not item['known'] and item['severity']=='error'
    assert 'not in' in item['message']
    health={'print_error':True,'hms':[None,{'attr':-1,'code':1},{'attr':False,'code':2},{'attr':'bad','code':'nonsense'}]}
    assert catalog.decode(health)==[]
    with pytest.raises(ValueError):catalog.lookup('https://malicious.example/')


def test_same_fault_is_one_incident_ack_does_not_clear_and_recurrence_is_new(tmp_path):
    center=ErrorCenter(tmp_path)
    try:
        for _ in range(5):center.observe_printer(printer([fan()]),'TESTPRINTER')
        rows=center.snapshot(printer([fan()]),'TESTPRINTER')['incidents']
        assert len(rows)==1 and rows[0]['active']
        original=rows[0]['id']
        center.acknowledge(original)
        assert center.snapshot(printer([fan()]),'TESTPRINTER')['active_count']==1
        assert center.snapshot(printer([fan()]),'TESTPRINTER')['unacknowledged_count']==0
        center.observe_printer(printer(), 'TESTPRINTER')
        assert not center.list(center.scope('TESTPRINTER'))[0]['active']
        center.observe_printer(printer([fan()]),'TESTPRINTER')
        rows=center.list(center.scope('TESTPRINTER'))
        assert len(rows)==2 and rows[0]['id']!=original and rows[0]['active']
    finally:center.close()


def test_stale_or_absent_hms_report_does_not_falsely_resolve(tmp_path):
    center=ErrorCenter(tmp_path)
    try:
        center.observe_printer(printer([fan()]),'TESTPRINTER')
        center.observe_printer(printer(fresh=False),'TESTPRINTER')
        assert center.list(center.scope('TESTPRINTER'))[0]['active']
        # A fresh push that has never reported HMS cannot prove old HMS faults clear.
        center.observe_printer({'fresh':True,'telemetry':build_telemetry({'print_error':0})},'TESTPRINTER')
        assert center.list(center.scope('TESTPRINTER'))[0]['active']
        center.observe_printer(printer(),'TESTPRINTER')
        assert not center.list(center.scope('TESTPRINTER'))[0]['active']
    finally:center.close()


def test_history_and_acknowledgment_survive_restart_without_printer_identity(tmp_path):
    center=ErrorCenter(tmp_path);center.observe_printer(printer([fan()]),'SECRETDEVICEIDENTITY')
    row=center.list(center.scope('SECRETDEVICEIDENTITY'))[0];center.acknowledge(row['id']);center.close()
    restored=ErrorCenter(tmp_path)
    try:
        row=restored.list(restored.scope('SECRETDEVICEIDENTITY'))[0]
        assert row['active'] and row['acknowledged_at']
        assert 'SECRETDEVICEIDENTITY' not in json.dumps(restored.snapshot(printer([fan()]),'SECRETDEVICEIDENTITY'))
        assert not restored.list(restored.scope('OTHER'))[0]['active']
    finally:restored.close()


def test_printer_message_callback_records_fault_even_when_monitoring_stopped(client):
    monitor=client.app.state.monitor;device=monitor.printer
    device.config.serial=monitor.settings.printer.serial='TESTPRINTER'
    device.connected=True;device.client=object()
    raw={'print':{'gcode_state':'PAUSE','command':'push_status','hms':[fan()],'print_error':0}}
    device._on_message(device.client,None,SimpleNamespace(payload=json.dumps(raw)))
    assert not monitor.running
    rows=monitor.errors.snapshot(device.snapshot(),'TESTPRINTER')['incidents']
    assert len(rows)==1 and rows[0]['code']=='HMS_0300-0300-0001-0001'
    device.client=None


def test_application_events_and_gemini_failure_are_recorded_with_private_values_removed(client,headers):
    monitor=client.app.state.monitor
    monitor.settings.printer.access_code='MYCODE12'
    monitor.store.add('error','Camera failed','MYCODE12 /Users/private/person/file')
    assert client.post('/api/gemini/chat',headers=headers,json={'message':'Hello'}).status_code==400
    result=client.get('/api/errors').json()
    text=json.dumps(result)
    assert 'MYCODE12' not in text and '/Users/private' not in text
    assert any(r['title']=='Gemini request failed' for r in result['incidents'])
    assert any(r['title']=='Camera failed' for r in result['incidents'])


def test_ack_and_export_do_not_send_printer_commands(client,headers,monkeypatch):
    monitor=client.app.state.monitor
    monkeypatch.setattr(monitor.printer,'command',lambda *a,**k:pytest.fail('Acknowledgment must never command the printer'))
    monitor.store.add('error','Test fault','A recorded error.')
    identity=client.get('/api/errors').json()['incidents'][0]['id']
    assert client.post(f'/api/errors/{identity}/acknowledge').status_code==403
    assert client.post(f'/api/errors/{identity}/acknowledge',headers=headers).status_code==200
    assert client.get('/api/errors/export').status_code==200
    assert client.post('/api/errors/acknowledge-all',headers=headers).status_code==200


def test_lookup_search_and_failing_refresh_keep_offline_catalog(client,headers,monkeypatch):
    known=client.get('/api/errors/lookup',params={'code':'HMS_0300-0300-0001-0001'})
    assert known.status_code==200 and known.json()['known']
    search=client.get('/api/errors/search',params={'q':'cooling fan'}).json()
    assert search['total']>0 and len(search['results'])<=60
    original=client.app.state.monitor.errors.catalog.status()
    def no_network(*a,**k):raise httpx.ConnectError('Unavailable')
    monkeypatch.setattr('httpx.Client.stream',no_network)
    assert client.post('/api/errors/catalog/refresh',headers=headers).status_code==409
    assert client.app.state.monitor.errors.catalog.status()==original


def test_gemini_receives_public_guide_links_but_not_identifying_url_parameters(client):
    from app.gemini import redact
    monitor=client.app.state.monitor
    guide=monitor.errors.catalog.lookup('0300-4000')['guide_url']
    data=redact({'guide_url':guide,'other_url':'https://example.com/private','nested':{'guide_url':guide+'&d=PRIVATEDEVICE'}},monitor)
    assert data['guide_url']==guide
    assert 'other_url' not in data and data['nested']=={}

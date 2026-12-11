import json
import time
from types import SimpleNamespace

import pytest

from app.control import control_status, firmware_version
from app.printer import BambuPrinter


@pytest.mark.parametrize('flag',[0,65536,90783,90767])
def test_p1_filament_assist_flag_does_not_block_working_lan_controls(flag):
    # Actual P1S 01.10 status can omit fun with Developer Mode on. The vendor
    # defines flag3 bit 16 as external filament-change assistance.
    status=control_status({'flag3':flag},'01.10.00.00','lan')
    assert not status['blocked'] and status['manual_allowed']
    assert status['signature_required'] is None
    assert status['evidence'] is None and status['state']=='unverified'


def test_fun_is_authoritative_when_developer_mode_changes():
    blocked=control_status({'fun':'3EC1AFFF9CFF','flag3':65536})
    assert blocked['blocked'] and blocked['evidence'] == 'fun'
    enabled=control_status({'fun':'3EC18FFF9CFF','flag3':65536})
    assert not enabled['blocked'] and enabled['state'] == 'compatible'
    assert enabled['signature_required'] is False


@pytest.mark.parametrize('value',[None,False,'','bad hex','-1',[],{},'f'*100])
def test_malformed_fun_never_uses_filament_assist_as_authorization(value):
    status=control_status({'fun':value,'flag3':65536})
    assert not status['blocked'] and status['signature_required'] is None


def test_firmware_fallback_only_blocks_cloud_on_protected_versions():
    assert control_status({},'01.10.00.00','cloud')['blocked']
    assert not control_status({},'01.07.00.00','cloud')['blocked']
    assert control_status({},'01.10.00.00','lan')['state'] == 'unverified'
    assert control_status({})['signature_required'] is None


def test_firmware_parser_only_exposes_valid_ota_version():
    assert firmware_version({'module':[{'name':'ota','sw_ver':'01.10.00.00','sn':'private-device-id'}]}) == '01.10.00.00'
    for info in (None,{'module':None},{'module':[None,{'name':'ota','sw_ver':'unexpected secret'}]}):
        assert firmware_version(info) is None


def printer_with_report(report=None):
    printer=BambuPrinter()
    printer.connected=True
    printer.state_at=time.monotonic()
    printer.report={'gcode_state':'RUNNING',**(report or {})}
    return printer


@pytest.mark.parametrize('action,state',[('pause','RUNNING'),('resume','PAUSE'),('stop','RUNNING')])
def test_protected_printer_never_publishes_unsigned_print_commands(action,state):
    printer=printer_with_report({'fun':'3EC1AFFF9CFF','gcode_state':state})
    printer.client=SimpleNamespace(publish=lambda *args,**kwargs:pytest.fail('Blocked command was published'))
    with pytest.raises(RuntimeError,match='Bambu-signed commands'):
        printer.command(action)


def test_late_authorization_change_blocks_pending_dispatch():
    printer=printer_with_report()
    printer.client=SimpleNamespace(publish=lambda *args,**kwargs:pytest.fail('Late blocked command was published'))
    def dispatch(send):
        printer.report['fun']='3EC1AFFF9CFF'
        return send()
    with pytest.raises(RuntimeError,match='Bambu-signed commands'):
        printer.command('pause',dispatch)
    assert printer.pending_command is None


def test_get_version_updates_control_metadata_without_freshening_print_state():
    printer=BambuPrinter(); client=object(); printer.client=client
    printer._on_message(client,None,SimpleNamespace(payload=json.dumps({'info':{'module':[{'name':'ota','sw_ver':'01.10.00.00'}]}})))
    assert printer.snapshot()['control']['firmware'] == '01.10.00.00'
    assert printer.state_at == 0
    for payload in ('[]','null','{"print": []}'):
        printer._on_message(client,None,SimpleNamespace(payload=payload))


def test_matched_command_rejection_is_immediate_and_does_not_echo_secrets():
    printer=printer_with_report()
    def publish(topic,payload,qos):
        request=json.loads(payload)['print']
        ack={'print':{'command':request['command'],'sequence_id':request['sequence_id'],'result':'fail','reason':'private-payload'}}
        printer._on_message(printer.client,None,SimpleNamespace(payload=json.dumps(ack)))
        return SimpleNamespace(rc=0,wait_for_publish=lambda timeout:None,is_published=lambda:True)
    printer.client=SimpleNamespace(publish=publish)
    with pytest.raises(RuntimeError,match='printer rejected') as error:
        printer.command('pause')
    assert 'private-payload' not in str(error.value)
    assert 'rejected' in printer.snapshot()['control']['last_error']
    assert printer.pending_command is None


def test_unrelated_failure_does_not_reject_current_command():
    printer=printer_with_report(); printer.client=object()
    printer.pending_command={'action':'pause','sequence':'100','rejected':False}
    for command,sequence in (('stop','100'),('pause','99')):
        printer._on_message(printer.client,None,SimpleNamespace(payload=json.dumps({'print':{'command':command,'sequence_id':sequence,'result':'fail'}})))
    assert not printer.pending_command['rejected']


def test_arming_is_blocked_when_printer_reports_signatures_required(client,monkeypatch):
    monitor=client.app.state.monitor
    monitor.running=True
    monitor.result_at=time.monotonic()
    monitor.settings.detection.first_layer_guard=False
    monkeypatch.setattr(monitor.camera,'snapshot',lambda:{'fresh':True})
    monitor.printer.connected=True
    monitor.printer.state_at=time.monotonic()
    monitor.printer.report={'gcode_state':'RUNNING','fun':'3EC1AFFF9CFF'}
    try:
        with pytest.raises(ValueError,match='Bambu-signed commands'):
            monitor.set_armed(True)
        assert not monitor.armed
    finally:monitor.running=False


def test_manual_api_cannot_bypass_protected_control_gate(client,headers,monkeypatch):
    monitor=client.app.state.monitor
    monitor.printer.connected=True
    monitor.printer.state_at=time.monotonic()
    monitor.printer.report={'gcode_state':'RUNNING','fun':'3EC1AFFF9CFF'}
    response=client.post('/api/printer/command',headers=headers,json={'action':'pause'})
    assert response.status_code == 409
    assert 'requires Bambu-signed commands' in response.json()['detail']
    assert not monitor.armed


def test_manual_pause_api_accepts_p1s_missing_fun_and_confirms_reported_state(client,headers):
    printer=client.app.state.monitor.printer
    printer.connected=True;printer.state_at=time.monotonic()
    printer.report={'gcode_state':'RUNNING','flag3':90767}
    published=[]
    def publish(topic,payload,qos):
        published.append(json.loads(payload))
        with printer.condition:
            printer.report['gcode_state']='PAUSE';printer.state_revision+=1
            printer.condition.notify_all()
        return SimpleNamespace(rc=0,wait_for_publish=lambda timeout:None,is_published=lambda:True)
    printer.client=SimpleNamespace(publish=publish,disconnect=lambda:None,loop_stop=lambda:None)
    response=client.post('/api/printer/command',headers=headers,json={'action':'pause'})
    assert response.status_code==200,response.text
    assert response.json()['confirmed']
    assert published[0]['print']['command']=='pause'

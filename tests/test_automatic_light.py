from copy import deepcopy
from types import SimpleNamespace
import json
import threading

import pytest

from app.automatic_light import AutomaticLight
from app.config import LightingConfig,load_settings
from app.printer import BambuPrinter


def report(state='RUNNING',mode='off',fresh=True,session='before',age=0):
    return {'fresh':fresh,'state':state,'filename':'part.3mf','telemetry':{'hardware':{'chamber_light':mode}},
            'report_meta':{'session':session,'field_ages':{'lights_report':age}}}


def policy():
    value=AutomaticLight();value.context('TEST',LightingConfig(enabled=True));return value


@pytest.mark.parametrize('state',['PREPARE','SLICING','RUNNING','PAUSE'])
def test_active_or_paused_job_gets_light_on_once_then_waits_for_report(state):
    value=policy();printer=report(state)
    request=value.observe(printer,now=100);assert request
    value.authorize(request,printer);value.finish(request,now=100)
    for now in [101,105,114]:assert value.observe(printer,now=now) is None
    printer['telemetry']['hardware']['chamber_light']='on'
    assert value.observe(printer,now=120) is None and value.snapshot()['phase']=='on'
    assert value.observe(printer,now=200) is None


@pytest.mark.parametrize('state',['IDLE','FINISH','FAILED','UNKNOWN'])
def test_idle_completed_and_failed_jobs_do_not_turn_light_on(state):
    assert policy().observe(report(state),now=100) is None


@pytest.mark.parametrize('change',[{'mode':'on'},{'mode':None},{'fresh':False},{'age':31},{'age':None}])
def test_on_unknown_or_stale_light_reports_never_publish(change):
    assert policy().observe(report(**change),now=100) is None


def test_new_connection_after_power_restore_and_later_off_reports_are_handled():
    value=policy();request=value.observe(report(),now=100);value.finish(request,now=100)
    assert value.observe(report(),now=105) is None
    recovered=report('PAUSE',session='after')
    request=value.observe(recovered,now=105);assert request
    value.finish(request,now=105)
    assert value.observe(report('RUNNING','on',session='after'),now=110) is None
    assert value.observe(report('RUNNING','off',session='after'),now=121)


def test_disabled_or_changed_job_withdraws_a_pending_request_and_failures_back_off():
    value=AutomaticLight();value.context('TEST',LightingConfig())
    assert value.observe(report(),now=100) is None
    value.context('TEST',LightingConfig(enabled=True));request=value.observe(report(),now=100)
    with pytest.raises(RuntimeError):value.authorize(request,report('FINISH'))
    value.context('TEST',LightingConfig(enabled=False))
    with pytest.raises(RuntimeError):value.authorize(request,report())
    value.context('TEST',LightingConfig(enabled=True));request=value.observe(report(),now=101)
    value.finish(request,error='MQTT unavailable',now=101)
    assert value.observe(report(),now=130) is None and value.snapshot()['error']
    assert value.observe(report(),now=162)


def test_toggle_saves_live_preserves_credentials_and_defaults_off(client,headers,monkeypatch):
    monitor=client.app.state.monitor;monitor.running=True;monitor.settings.printer.access_code='KEEPCODE'
    monkeypatch.setattr(monitor.printer,'command',lambda *a,**k:pytest.fail('Saving the preference does not synchronously send a command'))
    assert client.get('/api/lighting').json()['settings']['enabled'] is False
    assert client.put('/api/lighting/settings',json={'enabled':True}).status_code==403
    response=client.put('/api/lighting/settings',headers=headers,json={'enabled':True})
    assert response.status_code==200 and response.json()['settings']['enabled']
    assert load_settings().lighting.enabled and load_settings().printer.access_code=='KEEPCODE'
    assert client.put('/api/lighting/settings',headers=headers,json={'enabled':False}).status_code==200
    assert not load_settings().lighting.enabled
    monitor.running=False


def test_service_light_control_works_without_monitoring_and_keeps_protection_armed(client,headers,monkeypatch):
    monitor=client.app.state.monitor;monitor.armed=True;calls=[];state=report()
    client.put('/api/lighting/settings',headers=headers,json={'enabled':True})
    monkeypatch.setattr(monitor.printer,'snapshot',lambda:deepcopy(state))
    def command(action,dispatch=None):
        dispatch(lambda:calls.append(action))
        return {'message':'Light-on delivered.','confirmed':False}
    monkeypatch.setattr(monitor.printer,'command',command)
    monitor.check_automatic_light();monitor.check_automatic_light()
    assert calls==['light_on'] and monitor.armed and not monitor.running
    state['telemetry']['hardware']['chamber_light']='on';monitor.check_automatic_light()
    assert monitor.automatic_light.snapshot()['phase']=='on'
    entries=client.get('/api/events/history?source=lighting&category=automation').json()['items']
    assert any(row['outcome']=='delivered' for row in entries)


def test_busy_print_control_and_lifecycle_changes_take_priority(client,headers,monkeypatch):
    monitor=client.app.state.monitor
    client.put('/api/lighting/settings',headers=headers,json={'enabled':True})
    monkeypatch.setattr(monitor.printer,'snapshot',lambda:report())
    monkeypatch.setattr(monitor.printer,'command',lambda *a,**k:pytest.fail('Busy printer control must take priority'))
    monitor.action_in_progress=True;monitor.check_automatic_light();monitor.action_in_progress=False
    monitor.lifecycle_lock.acquire()
    try:monitor.check_automatic_light()
    finally:monitor.lifecycle_lock.release()
    monitor.printer.command_lock.acquire()
    try:monitor.check_automatic_light()
    finally:monitor.printer.command_lock.release()


def test_light_report_freshness_is_exposed_without_changing_command_permissions():
    printer=BambuPrinter();client=object();printer.client=client;printer.connected=True
    printer._on_message(client,None,SimpleNamespace(payload=json.dumps({'print':{'gcode_state':'RUNNING','lights_report':[{'node':'chamber_light','mode':'off'}]}}).encode()))
    state=printer.snapshot()
    assert state['telemetry']['hardware']['chamber_light']=='off'
    assert 0<=state['report_meta']['field_ages']['lights_report']<1

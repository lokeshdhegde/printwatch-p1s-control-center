"""Studio payload and recovery reheating tests; no real printer connection."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from app.config import PowerRecoveryConfig
from app.power_recovery import PowerRecovery, POWER_LOSS_PROMPT
from app.printer import BambuPrinter
from app.recovery_protocol import power_loss_resume_body
from test_power_recovery import report,outage,verify


def make_recovery(tmp_path):
    value=PowerRecovery(tmp_path/'recovery');value.context('TEST',PowerRecoveryConfig(enabled=True))
    value.observe(report(),now=0,wall=1000)
    paused=outage(value);paused.update(nozzle_temp=75,nozzle_target=0,bed_temp=25,bed_target=0)
    request=verify(value,paused)
    value.finish(request,{'confirmed':True})
    return value


@pytest.mark.parametrize('job_id',[None,'',0,1234567890123456789,'1234567890123456789'])
def test_matches_studio_error_resume_payload_with_cold_heaters(job_id):
    printer=BambuPrinter();printer.connected=True;sent=[]
    def publish(topic,payload,qos):
        sent.append(json.loads(payload))
        printer.report['gcode_state']='RUNNING';printer.state_revision+=1
        return SimpleNamespace(rc=0,wait_for_publish=lambda timeout:None,is_published=lambda:True)
    client=SimpleNamespace(publish=publish);printer.client=client
    raw=report('PAUSE',code=POWER_LOSS_PROMPT)['telemetry']['reported']
    raw.update(nozzle_temper=75,nozzle_target_temper=0,bed_temper=25,bed_target_temper=0)
    if job_id is not None:raw['job_id']=job_id
    printer._on_message(client,None,SimpleNamespace(payload=json.dumps({'print':raw})))
    assert printer.command('resume')['confirmed']
    body=sent[0]['print'];body.pop('sequence_id')
    assert body=={'command':'resume','param':'reserve','err':str(POWER_LOSS_PROMPT),'job_id':'' if job_id is None else str(job_id)}
    assert len(sent)==1 and set(sent[0])=={'print'}
    assert printer.report['nozzle_target_temper']==0  # Firmware owns reheating; app never sets heaters.


def test_normal_pause_resume_keeps_studio_normal_resume_payload():
    printer=BambuPrinter();printer.connected=True;sent=[]
    def publish(topic,payload,qos):
        sent.append(json.loads(payload));printer.report['gcode_state']='RUNNING';printer.state_revision+=1
        return SimpleNamespace(rc=0,wait_for_publish=lambda timeout:None,is_published=lambda:True)
    client=SimpleNamespace(publish=publish);printer.client=client
    printer._on_message(client,None,SimpleNamespace(payload=json.dumps({'print':report('PAUSE')['telemetry']['reported']})))
    printer.command('resume')
    assert sent[0]['print']['param']=='' and 'err' not in sent[0]['print']


def test_missing_mqtt_ack_still_accepts_fresh_printer_confirmation_without_republishing():
    printer=BambuPrinter();printer.connected=True;sent=[]
    def publish(topic,payload,qos):
        sent.append(json.loads(payload));printer.report['gcode_state']='RUNNING';printer.state_revision+=1
        return SimpleNamespace(rc=0,wait_for_publish=lambda timeout:None,is_published=lambda:False)
    client=SimpleNamespace(publish=publish);printer.client=client
    printer._on_message(client,None,SimpleNamespace(payload=json.dumps({'print':report('PAUSE',code=POWER_LOSS_PROMPT)['telemetry']['reported']})))
    result=printer.command('resume')
    assert result['confirmed'] and not result['delivered'] and len(sent)==1
    assert 'not repeated' in result['message']


@pytest.mark.parametrize('change',['stale_error','cleared_error','wrong_error','invalid_job'])
def test_error_specific_resume_rejects_changed_or_stale_context(change):
    state=report('PAUSE',code=POWER_LOSS_PROMPT)
    if change=='stale_error':state['report_meta']['field_ages']['print_error']=90
    if change=='cleared_error':state['telemetry']['reported']['print_error']=0
    if change=='wrong_error':state['telemetry']['reported']['print_error']=0x0300400D
    if change=='invalid_job':
        state['telemetry']['reported']['job_id']=True;state['report_meta']['field_ages']['job_id']=0
    with pytest.raises(ValueError):power_loss_resume_body(state)


@pytest.mark.parametrize('age',[None,-1,True,float('nan'),float('inf')])
def test_unreported_job_id_uses_studio_empty_default(age):
    state=report('PAUSE',code=POWER_LOSS_PROMPT)
    state['telemetry']['reported']['job_id']='previous-connection-id'
    if age is not None:state['report_meta']['field_ages']['job_id']=age
    assert power_loss_resume_body(state)['job_id']==''


def test_unchanged_job_id_from_this_connection_does_not_expire_between_deltas():
    state=report('PAUSE',code=POWER_LOSS_PROMPT)
    state['telemetry']['reported']['job_id']='current-connection-id'
    state['report_meta']['field_ages']['job_id']=600
    assert power_loss_resume_body(state)['job_id']=='current-connection-id'


def test_running_during_firmware_reheat_is_not_printing_success(tmp_path):
    value=make_recovery(tmp_path)
    assert value.snapshot()['phase']=='reheating'
    state=report(session='after');state.update(nozzle_temp=75,nozzle_target=220,bed_temp=25,bed_target=55)
    state['telemetry']['reported']['stg_cur']=7
    for now in range(650,1250,20):
        assert value.observe(state,now=now,wall=1000+now) is None
        assert value.snapshot()['phase']=='reheating' and value.snapshot()['pending']
    state.update(nozzle_temp=220,bed_temp=55);state['telemetry']['reported'].update(stg_cur=0,mc_print_line_number=1100)
    assert value.observe(state,now=1260,wall=2260) is None
    assert value.snapshot()['phase']=='resumed' and not value.snapshot()['pending']


def test_no_acknowledgement_does_not_repeat_resume_and_reports_can_verify_recovery(tmp_path):
    value=make_recovery(tmp_path)
    value.data['error']='Publication not confirmed'
    state=report(session='after');state['telemetry']['reported']['mc_print_line_number']=1100
    assert value.observe(state,now=700,wall=1700) is None
    assert value.snapshot()['phase']=='resumed' and not value.snapshot()['error']


def test_recovery_only_observes_cold_print_progress_without_sending_extra_actions(tmp_path):
    value=make_recovery(tmp_path)
    state=report(session='after');state.update(nozzle_temp=75,nozzle_target=0)
    state['telemetry']['reported']['mc_print_line_number']=1010
    assert value.observe(state,now=700,wall=1700) is None
    for now in (701,702,703):assert value.observe(state,now=now,wall=1000+now) is None
    state['telemetry']['reported']['mc_print_line_number']=1020
    assert value.observe(state,now=704,wall=1704) is None
    assert value.snapshot()['phase']=='reheating'
    restored=PowerRecovery(value.root);restored.context('TEST',PowerRecoveryConfig(enabled=True))
    for now in (800,900,1000):assert restored.observe(state,now=now,wall=1000+now) is None
    assert restored.snapshot()['phase']=='reheating'
    assert restored.snapshot()['attempted']


@pytest.mark.parametrize('case',['heating','homing','stale_temperatures','stale_stage','pre_resume_stage'])
def test_recovery_observation_never_triggers_printer_actions(tmp_path,case):
    value=make_recovery(tmp_path)
    state=report(session='after');state.update(nozzle_temp=75,nozzle_target=0)
    if case=='heating':state['telemetry']['reported']['stg_cur']=7
    if case=='homing':state['telemetry']['reported']['stg_cur']=13
    if case=='stale_temperatures':state['report_meta']['field_ages']['nozzle_temper']=30
    if case=='stale_stage':state['report_meta']['field_ages']['stg_cur']=30
    if case=='pre_resume_stage':value.data['resume_requested_at']=1699
    for step in range(10):
        state['telemetry']['reported']['mc_print_line_number']=1010+step*10
        if case=='pre_resume_stage':state['report_meta']['field_ages']['stg_cur']=2+step*10
        assert value.observe(state,now=700+step*10,wall=1700+step*10) is None
    assert not value.data.get('thermal_pause_attempted')


@pytest.mark.parametrize('action',['pause','stop','light_on','nozzle'])
def test_power_recovery_authorization_only_permits_resume(tmp_path,action):
    value=PowerRecovery(tmp_path/'recovery');value.context('TEST',PowerRecoveryConfig(enabled=True))
    value.observe(report(),now=0,wall=1000)
    state=outage(value);request=verify(value,state)
    request['action']=action
    with pytest.raises(RuntimeError,match='only supports the standard Resume'):value.authorize(request,state)


def test_service_sends_only_one_resume_then_observes_firmware(client,monkeypatch):
    monitor=client.app.state.monitor;monitor.configure_power_recovery(PowerRecoveryConfig(enabled=True))
    state=report();calls=[];clock=[1000]
    monkeypatch.setattr('app.power_recovery.time.monotonic',lambda:clock[0])
    monkeypatch.setattr(monitor.printer,'snapshot',lambda:deepcopy(state))
    def command(action,dispatch=None,**kwargs):
        assert kwargs=={'isolated':True}
        dispatch(lambda:calls.append(action))
        return {'confirmed':True,'message':'Synthetic RUNNING confirmation'}
    monkeypatch.setattr(monitor.printer,'command',command)
    monitor.check_power_recovery();state['fresh']=False;monitor.check_power_recovery()
    state=report('PAUSE',session='after',code=POWER_LOSS_PROMPT);state.update(nozzle_temp=75,nozzle_target=0)
    for step in range(4):
        clock[0]=1010+step*10;state['report_meta']['progress_revision']=step;monitor.check_power_recovery()
    state=report(session='after');state.update(nozzle_temp=75,nozzle_target=0)
    for step in range(20):
        clock[0]=1100+step*10;state['telemetry']['reported']['mc_print_line_number']=1100+step*10
        monitor.check_power_recovery()
    assert calls==['resume']

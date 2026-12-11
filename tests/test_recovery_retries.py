"""Retry scheduling and delivery boundaries use synthetic telemetry only."""
from copy import deepcopy
from types import SimpleNamespace
import json

import pytest

from app.config import PowerRecoveryConfig,load_settings
from app.power_recovery import PowerRecovery,POWER_LOSS_PROMPT
from app.printer import BambuPrinter
from test_power_recovery import report


def full(state,revision):
    meta=state['report_meta'];meta.update(revision=revision,progress_revision=revision)
    meta['field_revisions']=dict.fromkeys(state['telemetry']['reported'],revision)
    meta['field_ages']=dict.fromkeys(state['telemetry']['reported'],0)
    return state


def start(tmp_path,**config):
    value=PowerRecovery(tmp_path/'recovery');value.context('TEST',PowerRecoveryConfig(enabled=True,**config))
    value.observe(report(),now=0,wall=1000);value.observe(report(fresh=False),now=1,wall=1001)
    state=report('PAUSE',session='after',code=POWER_LOSS_PROMPT)
    state.update(nozzle_temp=75,nozzle_target=0)
    request=None
    for tick in (20,30,40):request=value.observe(full(state,tick),now=tick,wall=1000+tick)
    assert request['action']=='resume' and request['attempt']==1
    value.finish(request,error='MQTT acknowledgement missing')
    return value,state


def refreshed_check(value,state):
    due=value._next_retry();now=due-1000
    refresh=value.observe(state,now=now,wall=due)
    assert refresh['action']=='refresh_status'
    revision=state['report_meta']['revision']
    assert value.observe(state,now=now+.1,wall=due+.1) is None
    assert value.snapshot()['phase']=='refreshing'
    result=None
    for offset in (1,11,21):
        revision+=1;full(state,revision)
        result=value.observe(state,now=now+offset,wall=due+offset)
    return result


def test_default_three_minute_retry_needs_new_reports_and_stability(tmp_path):
    value,state=start(tmp_path)
    assert value.snapshot()['next_retry_at']==1220
    assert value.observe(state,now=219,wall=1219) is None
    request=refreshed_check(value,state)
    assert request['action']=='resume' and request['attempt']==2
    value.authorize(request,state)
    assert value.snapshot()['attempt_count']==2 and value.snapshot()['max_attempts']==3


def test_three_attempt_limit_then_fresh_status_confirms_exhaustion(tmp_path):
    value,state=start(tmp_path)
    for attempt in (2,3):
        request=refreshed_check(value,state)
        assert request['attempt']==attempt
        value.finish(request,error='Still unconfirmed')
    assert refreshed_check(value,state) is None
    assert value.snapshot()['phase']=='exhausted' and value.snapshot()['error']
    assert value.snapshot()['attempt_count']==3 and value.snapshot()['next_retry_at'] is None


def test_restart_keeps_count_deadline_and_requires_another_fresh_status_check(tmp_path):
    value,state=start(tmp_path);due=value.snapshot()['next_retry_at']
    restarted=PowerRecovery(value.root);restarted.context('TEST',PowerRecoveryConfig(enabled=True))
    assert restarted.snapshot()['attempt_count']==1
    assert restarted.observe(state,now=200,wall=1200) is None
    assert restarted.snapshot()['next_retry_at']==due
    request=refreshed_check(restarted,state)
    assert request['attempt']==2
    restarted.finish(request,error='Uncertain')
    again=PowerRecovery(value.root);again.context('TEST',PowerRecoveryConfig(enabled=True))
    assert again.snapshot()['attempt_count']==2


@pytest.mark.parametrize('state_name,stage',[('RUNNING',0),('RUNNING',7),('PREPARE',13),('SLICING',0),('PAUSE',7),('PAUSE',2),('PAUSE',13),('PAUSE',14),('PAUSE',24)])
def test_firmware_activity_never_retries_even_after_deadline(tmp_path,state_name,stage):
    value,state=start(tmp_path)
    state['state']=state_name;state['telemetry']['reported'].update(gcode_state=state_name,stg_cur=stage)
    for tick in (300,600,900):
        assert value.observe(full(state,tick),now=tick,wall=1000+tick) is None
    assert value.snapshot()['attempt_count']==1


@pytest.mark.parametrize('change',['offline','manual_pause','runout','cleared_prompt','cancel','finished','changed_job'])
def test_invalid_or_user_changed_jobs_never_get_another_resume(tmp_path,change):
    value,state=start(tmp_path)
    if change=='offline':state['fresh']=False
    if change=='manual_pause':state['telemetry']['reported']['print_error']=0x03008001
    if change=='runout':state['telemetry']['reported']['print_error']=0x07008003
    if change=='cleared_prompt':state['telemetry']['reported']['print_error']=0
    if change=='cancel':value.cancel()
    if change=='finished':state['state']='FINISH';state['telemetry']['reported']['gcode_state']='FINISH'
    if change=='changed_job':
        state['filename']='other.3mf';state['telemetry']['reported'].update(subtask_name='other.3mf',gcode_file='/cache/other.3mf')
    for tick in (300,301,311,321,600):
        result=value.observe(full(state,tick),now=tick,wall=1000+tick)
        assert not result or result['action']=='refresh_status'
    assert value.snapshot()['attempt_count']<=1


def test_one_old_health_field_prevents_retry_after_refresh(tmp_path):
    value,state=start(tmp_path);due=value._next_retry();now=due-1000
    request=value.observe(state,now=now,wall=due)
    assert request['action']=='refresh_status'
    old=state['report_meta']['field_revisions']['hms']
    for offset in (1,2,3):
        full(state,50+offset);state['report_meta']['field_revisions']['hms']=old
        assert value.observe(state,now=now+offset,wall=due+offset) is None
    assert value.snapshot()['attempt_count']==1


def test_transient_toolhead_hms_does_not_cancel_delayed_retry(tmp_path):
    value,state=start(tmp_path)
    state['telemetry']['health']['hms']=[{'attr':0x05000300,'code':0x00010002}]
    state['telemetry']['reported']['hms']=state['telemetry']['health']['hms']
    assert value.observe(full(state,50),now=100,wall=1100) is None
    assert value.snapshot()['phase']=='blocked' and not value.data.get('manual_required')
    state['telemetry']['health']['hms']=[];state['telemetry']['reported']['hms']=[]
    restarted=PowerRecovery(value.root);restarted.context('TEST',PowerRecoveryConfig(enabled=True))
    # Clearing a fault never skips the original retry deadline or fresh-status
    # request. Once refreshed and stable, the ordinary second Resume is allowed.
    assert restarted.observe(state,now=200,wall=1200) is None
    assert restarted.snapshot()['phase']=='retry_wait'
    request=refreshed_check(restarted,state)
    assert request['action']=='resume' and request['attempt']==2
    restarted.authorize(request,state)


def test_manual_pause_still_inhibits_retry_after_faults_clear(tmp_path):
    value,state=start(tmp_path)
    state['telemetry']['reported']['print_error']=0x03008001
    assert value.observe(full(state,50),now=100,wall=1100) is None
    assert value.data['manual_required']
    state['telemetry']['reported']['print_error']=POWER_LOSS_PROMPT
    for tick in (300,310,320,600):
        assert value.observe(full(state,tick),now=tick,wall=1000+tick) is None
    assert value.snapshot()['phase']=='blocked' and value.snapshot()['attempt_count']==1


def test_manual_override_survives_restart_and_does_not_rebookmark_delayed_running_report(tmp_path):
    value,state=start(tmp_path);value.cancel(inhibit=True)
    running=report(session='after')
    restarted=PowerRecovery(value.root);restarted.context('TEST',PowerRecoveryConfig(enabled=True))
    assert restarted.observe(running,now=300,wall=1300) is None
    assert not restarted.data.get('bookmark') and restarted.snapshot()['phase']=='cancelled'
    assert restarted.observe(state,now=310,wall=1310) is None
    assert not restarted.data
    assert restarted.observe(state,now=500,wall=1500) is None


def test_already_accepted_resume_followed_by_pause_stays_manual(tmp_path):
    value,state=start(tmp_path)
    running=report(session='after');running.update(nozzle_temp=75,nozzle_target=220)
    assert value.observe(running,now=100,wall=1100) is None
    assert value.data['resume_accepted']
    assert value.observe(state,now=500,wall=1500) is None
    assert value.snapshot()['phase']=='blocked' and value.snapshot()['attempt_count']==1


def test_limit_does_not_keep_requesting_refreshes_or_new_attempts(tmp_path):
    value,state=start(tmp_path,max_attempts=1)
    assert refreshed_check(value,state) is None and value.snapshot()['phase']=='exhausted'
    for tick in (500,800,2000):assert value.observe(full(state,tick),now=tick,wall=1000+tick) is None
    assert value.snapshot()['phase']=='exhausted' and value.snapshot()['attempt_count']==1


def test_confirmed_running_acknowledgement_stops_retry_even_if_later_paused(tmp_path):
    value,state=start(tmp_path)
    request=refreshed_check(value,state)
    value.finish(request,{'confirmed':True})
    assert value.observe(state,now=1000,wall=2000) is None
    assert value.snapshot()['phase']=='blocked' and value.snapshot()['attempt_count']==2


def test_exhaustion_produces_one_persistent_app_error(client,monkeypatch,tmp_path):
    value,state=start(tmp_path,max_attempts=1);assert refreshed_check(value,state) is None
    monitor=client.app.state.monitor;monitor.power_recovery=value
    monkeypatch.setattr(monitor.printer,'snapshot',lambda:deepcopy(state))
    monitor.collect_errors();monitor.collect_errors()
    incidents=client.get('/api/errors').json()['incidents']
    matching=[item for item in incidents if item.get('code')=='PW_POWER_RECOVERY' and item.get('active')]
    assert len(matching)==1


def test_manual_command_lock_prevents_recovery_rebookmarking(client,monkeypatch):
    monitor=client.app.state.monitor
    monitor.configure_power_recovery(PowerRecoveryConfig(enabled=True))
    monkeypatch.setattr(monitor.printer,'snapshot',lambda:pytest.fail('Do not observe while a manual command holds the printer lock'))
    monitor.printer.command_lock.acquire()
    try:monitor.check_power_recovery()
    finally:monitor.printer.command_lock.release()


def test_retry_authorization_rechecks_connection_prompt_and_other_guards(tmp_path):
    value,state=start(tmp_path);request=refreshed_check(value,state)
    for change in ('connection','prompt','job','fault'):
        current=deepcopy(state)
        if change=='connection':current['report_meta']['session']='new'
        if change=='prompt':current['telemetry']['reported']['print_error']=0
        if change=='job':current['telemetry']['reported']['subtask_name']='different.3mf'
        with pytest.raises(RuntimeError):value.authorize(request,current,other_fault=change=='fault')


def test_api_saves_retry_controls_and_partial_updates_preserve_them(client,headers,monkeypatch):
    monitor=client.app.state.monitor
    monkeypatch.setattr(monitor.printer,'command',lambda *a,**k:pytest.fail('Saving never controls the printer'))
    assert client.put('/api/power-recovery/settings',headers=headers,json={'enabled':True,'retry_seconds':240,'max_attempts':4}).status_code==200
    result=client.put('/api/power-recovery/settings',headers=headers,json={'stable_seconds':30})
    assert result.status_code==200
    assert result.json()['settings']=={'enabled':True,'retry_seconds':240,'max_attempts':4,'stable_seconds':30,'stable_reports':3}
    saved=load_settings();assert saved.power_recovery.retry_seconds==240 and saved.power_recovery.max_attempts==4
    for patch in [{'retry_seconds':0},{'retry_seconds':1801},{'max_attempts':0},{'max_attempts':6}]:
        assert client.put('/api/power-recovery/settings',headers=headers,json=patch).status_code==422


def test_service_refreshes_reports_then_retries_only_the_resume_action(client,monkeypatch):
    monitor=client.app.state.monitor;monitor.configure_power_recovery(PowerRecoveryConfig(enabled=True,retry_seconds=60,max_attempts=2))
    clock=[1000.];wall=[2000.];state=report();calls=[];refreshes=[]
    monkeypatch.setattr('app.power_recovery.time.monotonic',lambda:clock[0])
    monkeypatch.setattr('app.power_recovery.time.time',lambda:wall[0])
    monkeypatch.setattr(monitor.printer,'snapshot',lambda:deepcopy(state))
    monkeypatch.setattr(monitor.printer,'request_status',lambda:refreshes.append(True))
    def command(action,dispatch=None,**kwargs):
        assert kwargs=={'isolated':True};dispatch(lambda:calls.append(action))
        raise RuntimeError('Synthetic publication uncertainty')
    monkeypatch.setattr(monitor.printer,'command',command)
    def tick(at,revision=None):
        clock[0]=1000+at;wall[0]=2000+at
        if revision is not None:full(state,revision)
        monitor.check_power_recovery()
    tick(0);state['fresh']=False;tick(1)
    state=report('PAUSE',session='after',code=POWER_LOSS_PROMPT)
    for at in (10,20,30):tick(at,at)
    assert calls==['resume']
    tick(89,31);assert not refreshes
    tick(90);assert refreshes==[True] and calls==['resume']
    tick(91,32);tick(101,33);tick(111,34)
    assert calls==['resume','resume']
    tick(171);tick(172,35)
    assert calls==['resume','resume'] and monitor.power_recovery.snapshot()['phase']=='exhausted'


@pytest.mark.parametrize('withdraw',[False,True])
def test_auto_resume_uses_disposable_transport_not_telemetry_publish(monkeypatch,withdraw):
    printer=BambuPrinter();printer.connected=True;instances=[]
    telemetry=SimpleNamespace(publish=lambda *a,**k:pytest.fail('Automatic Resume cannot enter the telemetry client queue'))
    printer.client=telemetry
    printer._on_message(telemetry,None,SimpleNamespace(payload=json.dumps({'print':report('PAUSE',code=POWER_LOSS_PROMPT)['telemetry']['reported']})))
    printer._command_endpoint={'host':'TEST','username':'TEST','password':'TEST','tls_context':object()}
    class Publisher:
        def __init__(self,endpoint):self.sent=[];self.closed=False;instances.append(self)
        def open(self):return self
        def publish(self,topic,payload,qos):
            self.sent.append(json.loads(payload));printer.report['gcode_state']='RUNNING';printer.state_revision+=1
            return SimpleNamespace(rc=0,wait_for_publish=lambda timeout:None,is_published=lambda:True)
        def close(self):self.closed=True
    monkeypatch.setattr('app.recovery_transport.OneAttemptPublisher',Publisher)
    def dispatch(send):
        if withdraw:raise RuntimeError('Withdrawn')
        return send()
    if withdraw:
        with pytest.raises(RuntimeError,match='Withdrawn'):printer.command('resume',dispatch=dispatch,isolated=True)
    else:
        assert printer.command('resume',dispatch=dispatch,isolated=True)['confirmed']
        body=instances[0].sent[0]['print'];assert body['command']=='resume' and body['param']=='reserve' and body['err']==str(POWER_LOSS_PROMPT)
    assert instances[0].closed and (not withdraw or not instances[0].sent) and printer.pending_command is None

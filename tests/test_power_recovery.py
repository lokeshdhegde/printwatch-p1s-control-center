"""Recovery scenarios use synthetic telemetry and mocked commands only."""
from copy import deepcopy
from types import SimpleNamespace
import json

import pytest

from app.config import PowerRecoveryConfig, BedGuardConfig
from app.power_recovery import PowerRecovery, POWER_LOSS_PROMPT
from app.printer import BambuPrinter
from app.bed_guard import BedGuard


def report(state='RUNNING', *, session='before', sample=1, progress=42, layer=84, total=200, code=0, name='part.3mf', fresh=True):
    raw={'gcode_state':state,'subtask_name':name,'gcode_file':'/cache/'+name,'task_id':'job-1',
         'mc_percent':progress,'layer_num':layer,'total_layer_num':total,'print_error':code,'hms':[],
         'nozzle_temper':220,'nozzle_target_temper':220,'bed_temper':55,'bed_target_temper':55,
         'stg_cur':0,'mc_print_line_number':1000}
    return {'fresh':fresh,'connected':fresh,'state':state,'progress':progress,'layer':layer,'total_layers':total,'layer_fresh':fresh,
            'filename':name,'control':{'blocked':False},'telemetry':{'reported':raw,'health':{'print_error':code,'hms':[]}},
            'nozzle_temp':220,'nozzle_target':220,'bed_temp':55,'bed_target':55,
            'report_meta':{'session':session,'revision':sample,'progress_revision':sample,'field_ages':dict.fromkeys(raw,0),
                           'field_revisions':dict.fromkeys(raw,sample)}}


@pytest.fixture
def recovery(tmp_path):
    value=PowerRecovery(tmp_path/'recovery');value.context('TEST',PowerRecoveryConfig(enabled=True))
    value.observe(report(),now=0,wall=1000)
    return value


def outage(value):
    value.observe(report(fresh=False),now=1,wall=1001)
    return report('PAUSE',session='after',code=POWER_LOSS_PROMPT)


def verify(value, state, start=620):
    result=None
    for offset in (0,10,20):
        state=deepcopy(state);state['report_meta']['progress_revision']=offset+100
        result=value.observe(state,now=start+offset,wall=1000+start+offset)
    return result


def test_waits_ten_minutes_for_real_progress_not_reconnect_timer(recovery):
    state=outage(recovery)
    for minute in range(10):
        boot=report('PAUSE',session='after',sample=minute+2,progress=0,layer=0,total=0,code=POWER_LOSS_PROMPT)
        assert recovery.observe(boot,now=minute*60+5,wall=1005+minute*60) is None
    assert not recovery.snapshot()['attempted']
    request=verify(recovery,state)
    assert request['action']=='resume' and recovery.snapshot()['attempted']
    recovery.authorize(request,state)


@pytest.mark.parametrize('temperatures',[
    {'nozzle_temp':75}, {'nozzle_temp':75,'nozzle_target':0,'bed_temp':30,'bed_target':0},
    {'nozzle_target':75}, {'nozzle_target':0}, {'nozzle_target':200},
    {'nozzle_temp':169}, {'nozzle_temp':None}, {'nozzle_temp':float('nan')},
    {'nozzle_temp':245}, {'bed_target':0}, {'bed_temp':30}, {'bed_temp':None},
])
def test_cold_or_zeroed_heaters_do_not_block_firmware_power_recovery(recovery,temperatures):
    state=outage(recovery);state.update(temperatures)
    request=verify(recovery,state)
    assert request and request['action']=='resume'
    recovery.authorize(request,state)


@pytest.mark.parametrize('field',['nozzle_temper','nozzle_target_temper','bed_temper','bed_target_temper'])
@pytest.mark.parametrize('age',[None,30,True])
def test_temperature_freshness_is_diagnostic_not_a_preheat_requirement(recovery,field,age):
    state=outage(recovery);state['report_meta']['field_ages'][field]=age
    assert verify(recovery,state)
    assert not recovery.snapshot()['temperatures']['fresh']


def test_cold_restoration_requires_stable_progress_not_a_hot_nozzle(recovery):
    cold=outage(recovery);cold['nozzle_temp']=75;cold['nozzle_target']=0
    assert recovery.observe(cold,now=700,wall=1700) is None
    assert recovery.snapshot()['stable_reports']==1
    cold['report_meta']['progress_revision']=2
    assert recovery.observe(cold,now=710,wall=1710) is None
    cold['report_meta']['progress_revision']=3
    request=recovery.observe(cold,now=720,wall=1720)
    assert request and request['action']=='resume'
    changed=deepcopy(cold);changed['telemetry']['reported']['print_error']=0
    with pytest.raises(RuntimeError):recovery.authorize(request,changed)


def test_bookmark_without_heater_targets_can_use_firmware_recovery(recovery):
    state=outage(recovery);recovery.data['bookmark'].pop('heater_targets');recovery._save()
    restarted=PowerRecovery(recovery.root);restarted.context('TEST',PowerRecoveryConfig(enabled=True))
    assert verify(restarted,state)


def test_saved_heater_diagnostics_do_not_override_firmware_recovery(recovery):
    cold=report();cold['nozzle_temp']=75
    recovery.observe(cold,now=1,wall=1001)
    state=outage(recovery)
    assert verify(recovery,state)
    assert recovery.snapshot()['saved_heater_targets'] is None


def test_unheated_bed_profile_is_allowed(recovery):
    state=report();state.update(bed_temp=28,bed_target=0)
    recovery.observe(state,now=1,wall=1001);outage(recovery)
    restored=report('PAUSE',session='after',code=POWER_LOSS_PROMPT)
    restored.update(bed_temp=28,bed_target=0)
    assert verify(recovery,restored)


def test_waiting_uses_distinct_progress_reports_and_resets_after_stale_status(recovery):
    state=outage(recovery)
    for tick in range(100):assert recovery.observe(state,now=tick+10,wall=tick+1010) is None
    assert recovery.snapshot()['stable_reports']==1
    stale=deepcopy(state);stale['fresh']=False
    recovery.observe(stale,now=120,wall=1120)
    assert recovery.snapshot()['stable_reports']==0
    assert verify(recovery,state,start=140)


@pytest.mark.parametrize('missing',['mc_percent','layer_num','total_layer_num','subtask_name','hms','print_error'])
def test_cached_fields_cannot_authorize_a_resume(recovery,missing):
    state=outage(recovery)
    state['report_meta']['field_ages'].pop(missing)
    if missing=='subtask_name':state['report_meta']['field_ages'].pop('gcode_file')
    assert verify(recovery,state) is None
    assert not recovery.snapshot()['attempted']


def test_network_reconnect_and_regular_pauses_are_not_power_recovery(recovery):
    outage(recovery)
    ordinary=report('PAUSE',session='after')
    assert verify(recovery,ordinary) is None
    assert recovery.snapshot()['phase']=='unconfirmed'
    recovery.cancel();recovery.observe(report('PAUSE'),now=700,wall=1700)
    recovery.observe(report(fresh=False),now=710,wall=1710)
    assert verify(recovery,report('PAUSE',session='again',code=POWER_LOSS_PROMPT),start=720) is None
    assert not recovery.snapshot()['pending']


@pytest.mark.parametrize('code',[0x03008001,0x0300400D,0x03008000,0x07FF8030])
def test_user_pause_runout_and_failed_recovery_do_not_resume(recovery,code):
    state=outage(recovery);recovery.observe(state,now=10,wall=1010)
    state['telemetry']['reported']['print_error']=code
    assert verify(recovery,state) is None
    assert recovery.snapshot()['phase']=='blocked'


def test_only_exact_power_loss_prompt_is_exempt_from_health_faults(recovery):
    state=outage(recovery)
    health=state['telemetry']['health']
    health['issues']=[{'key':'device_error:03008007','source':'printer','severity':'error'}]
    request=verify(recovery,state)
    assert request
    recovery.cancel();recovery.observe(report(),now=660,wall=1660)
    state=outage(recovery);health=state['telemetry']['health']
    health['issues']=[{'key':'device_error:03008007','source':'printer','severity':'error'}]
    health['issues'].append({'key':'device_hms:0300410000010001','severity':'fatal'})
    assert verify(recovery,state) is None
    health['issues'].pop()
    # Cleared health permits a fresh stability window, while all original
    # power-loss prompt and same-job checks still apply.
    assert verify(recovery,state,start=700)['action']=='resume'


@pytest.mark.parametrize('restored_name',[
    'part.gcode.3mf','/cache/part.gcode.3mf','ftp://printer/cache/part.3mf',
])
def test_restored_filename_extension_or_path_does_not_block_same_job(recovery,restored_name):
    state=outage(recovery)
    state['filename']=restored_name
    state['telemetry']['reported'].update(subtask_name=restored_name,gcode_file=restored_name)
    request=verify(recovery,state)
    assert request and request['action']=='resume'
    recovery.authorize(request,state)
    assert recovery.snapshot()['blockers']==[]


def test_title_entity_and_url_encoding_normalize_without_fuzzy_matching(recovery):
    before=report(name="Bracket&apos;s mount")
    recovery.observe(before,now=0,wall=1000)
    outage(recovery)
    state=report('PAUSE',session='after',code=POWER_LOSS_PROMPT,name='Bracket%27s%20mount.gcode.3mf')
    assert verify(recovery,state)


def test_matching_file_cannot_override_a_conflicting_title_or_real_task_id(recovery):
    state=outage(recovery)
    state['telemetry']['reported']['subtask_name']='different-print'
    assert verify(recovery,state) is None
    assert 'title' in recovery.snapshot()['message']
    state=report('PAUSE',session='after',code=POWER_LOSS_PROMPT,name='part.gcode.3mf')
    state['telemetry']['reported']['task_id']='new-job'
    assert verify(recovery,state) is None
    assert 'task id' in recovery.snapshot()['message']


def test_generic_plate_filename_alone_cannot_authorize_recovery(recovery):
    recovery.observe(report(name='plate_1.gcode'),now=0,wall=1000)
    outage(recovery)
    state=report('PAUSE',session='after',code=POWER_LOSS_PROMPT,name='/cache/plate_1.gcode')
    assert verify(recovery,state) is None
    assert 'generic plate' in recovery.snapshot()['message']


def test_restored_progress_blockers_are_specific_and_exposed(recovery):
    outage(recovery)
    state=report('PAUSE',session='after',code=POWER_LOSS_PROMPT,progress=0,layer=0,total=0)
    assert verify(recovery,state) is None
    snapshot=recovery.snapshot()
    assert snapshot['current_progress']==0 and snapshot['current_layer']==0
    assert any('placeholders' in reason for reason in snapshot['blockers'])
    wrong_total=report('PAUSE',session='after',code=POWER_LOSS_PROMPT,total=300)
    assert verify(recovery,wrong_total,start=680) is None
    assert any('total layer count' in reason for reason in recovery.snapshot()['blockers'])
    state=report('PAUSE',session='after',code=POWER_LOSS_PROMPT)
    assert verify(recovery,state,start=700)


def test_lan_title_restores_as_gcode_3mf_with_zero_task_ids(recovery):
    before=report(name='Test bracket')
    before['telemetry']['reported'].update(gcode_file='Metadata/plate_1.gcode',task_id='0',subtask_id='0')
    recovery.observe(before,now=0,wall=1000);outage(recovery)
    after=report('PAUSE',session='after',code=POWER_LOSS_PROMPT,name='Test bracket.gcode.3mf')
    after['telemetry']['reported'].update(task_id='0',subtask_id='0')
    after['telemetry']['health']['issues']=[{'key':'device_error:03008007','severity':'error','source':'printer'}]
    request=verify(recovery,after)
    assert request and request['action']=='resume'
    recovery.authorize(request,after)


@pytest.mark.parametrize('change',[{'name':'other.3mf'},{'progress':0},{'progress':76},{'layer':1},{'total':300}])
def test_wrong_file_or_unrestored_progress_stays_paused(recovery,change):
    outage(recovery)
    state=report('PAUSE',session='after',code=POWER_LOSS_PROMPT,**change)
    assert verify(recovery,state) is None
    assert not recovery.snapshot()['attempted']


def test_other_guards_block_resume_and_dispatch_rechecks(recovery):
    state=outage(recovery)
    for tick in (10,30,50):assert recovery.observe(state,now=tick,wall=1000+tick,other_fault=True) is None
    request=verify(recovery,state)
    with pytest.raises(RuntimeError):recovery.authorize(request,state,other_fault=True)
    changed=deepcopy(state);changed['filename']='other';changed['telemetry']['reported']['subtask_name']='other'
    with pytest.raises(RuntimeError):recovery.authorize(request,changed)
    state['control']['blocked']=True
    with pytest.raises(RuntimeError):recovery.authorize(request,state)


def test_attempt_marker_survives_restart_and_unconfirmed_command(recovery):
    state=outage(recovery);request=verify(recovery,state)
    recovery.finish(request,error='Delivery timed out')
    restarted=PowerRecovery(recovery.root);restarted.context('TEST',PowerRecoveryConfig(enabled=True))
    assert verify(restarted,state,start=700) is None
    assert restarted.snapshot()['attempted'] and restarted.snapshot()['last_error']=='Delivery timed out'
    assert restarted.snapshot()['phase']=='retry_wait' and restarted.snapshot()['attempt_count']==1
    assert (restarted.path.stat().st_mode & 0o777)==0o600
    assert 'TEST' not in restarted.path.read_text()


def test_bookmark_survives_app_restart_but_requires_new_recovery_prompt(recovery):
    restarted=PowerRecovery(recovery.root);restarted.context('TEST',PowerRecoveryConfig(enabled=True))
    state=report('PAUSE',session='after')
    assert verify(restarted,state) is None
    state['telemetry']['reported']['print_error']=POWER_LOSS_PROMPT
    assert verify(restarted,state,start=700)


def test_disable_and_cancel_withdraw_pending_actions(recovery):
    state=outage(recovery);request=verify(recovery,state)
    recovery.context('TEST',PowerRecoveryConfig(enabled=False))
    with pytest.raises(RuntimeError):recovery.authorize(request,state)
    assert not recovery.snapshot()['pending'] and not recovery.path.read_text().strip('{}')
    recovery.context('TEST',PowerRecoveryConfig(enabled=True));recovery.observe(report(),now=10,wall=1010)
    outage(recovery);recovery.cancel()
    assert verify(recovery,state) is None


def test_already_running_and_expired_jobs_never_send_resume(recovery):
    outage(recovery)
    assert recovery.observe(report(session='after'),now=20,wall=1020) is None
    assert recovery.snapshot()['phase']=='running' and not recovery.snapshot()['pending']
    recovery.observe(report(),now=30,wall=1030);outage(recovery)
    assert recovery.observe(report('PAUSE',session='after',code=POWER_LOSS_PROMPT),now=90000,wall=91000) is None
    assert recovery.snapshot()['phase']=='expired'


def test_reboot_does_not_tell_bed_guard_completed_model_must_be_removed(tmp_path,recovery):
    bed=BedGuard(tmp_path/'bed');bed.context('TEST','camera',BedGuardConfig(enabled=True))
    try:
        bed.observe(report(),now=0)
        before=dict(bed.data)
        outage(recovery)
        bed.observe(report('IDLE',session='after',progress=0,layer=0,total=0),recovering=recovery.protecting_interrupted_job())
        assert bed.data==before
    finally:bed.close()


def test_reconnect_discards_field_freshness_without_reusing_cached_bar():
    printer=BambuPrinter()
    class Client:
        def subscribe(self,*args,**kwargs):pass
        def publish(self,*args,**kwargs):pass
    client=Client();printer.client=client
    connected=SimpleNamespace(is_failure=False)
    printer._on_connect(client,None,None,connected,None)
    first=printer.snapshot()['report_meta']['session']
    payload=report()['telemetry']['reported']
    printer._on_message(client,None,SimpleNamespace(payload=json.dumps({'print':payload})))
    assert printer.snapshot()['report_meta']['field_ages']['mc_percent']<1
    assert printer.snapshot()['report_meta']['field_ages']['nozzle_temper']<1
    printer._on_disconnect(client,None,None,None,None)
    printer._on_connect(client,None,None,connected,None)
    printer._on_message(client,None,SimpleNamespace(payload=b'{"print":{"gcode_state":"PAUSE"}}'))
    state=printer.snapshot()
    assert state['progress'] is None  # A boot delta cannot revive the previous connection's job.
    assert state['report_meta']['session']!=first
    assert 'mc_percent' not in state['report_meta']['field_ages']
    assert 'nozzle_temper' not in state['report_meta']['field_ages']


def test_live_settings_api_preserves_credentials_and_cancel_sends_nothing(client,headers,monkeypatch):
    monitor=client.app.state.monitor;monitor.settings.printer.access_code='KEEPCODE';monitor.running=True
    monkeypatch.setattr(monitor.printer,'command',lambda *a,**k:pytest.fail('Saving/cancelling must not control the printer'))
    assert client.put('/api/power-recovery/settings',json={'enabled':True}).status_code==403
    result=client.put('/api/power-recovery/settings',headers=headers,json={'enabled':True})
    assert result.status_code==200 and result.json()['settings']['enabled']
    assert monitor.settings.printer.access_code=='KEEPCODE'
    assert client.post('/api/power-recovery/cancel',headers=headers).status_code==200
    assert client.put('/api/power-recovery/settings',headers=headers,json={'enabled':True,'stable_seconds':0}).status_code==422
    monitor.running=False


def test_service_sends_one_command_and_reports_failure_in_errors(client,headers,monkeypatch):
    monitor=client.app.state.monitor
    monitor.configure_power_recovery(PowerRecoveryConfig(enabled=True))
    calls=[];clock=[1000]
    monkeypatch.setattr('app.power_recovery.time.monotonic',lambda:clock[0])
    state=report();monkeypatch.setattr(monitor.printer,'snapshot',lambda:deepcopy(state))
    monitor.check_power_recovery()
    state['fresh']=False;monitor.check_power_recovery()
    state=report('PAUSE',session='after',code=POWER_LOSS_PROMPT)
    def command(action,dispatch=None,**kwargs):
        assert kwargs=={'isolated':True}
        dispatch(lambda:calls.append(action))
        raise RuntimeError('No RUNNING acknowledgement')
    monkeypatch.setattr(monitor.printer,'command',command)
    for tick in (1010,1020,1030,1040,1050):
        clock[0]=tick;state['report_meta']['progress_revision']=tick;monitor.check_power_recovery()
    assert calls==['resume']
    monitor.collect_errors()
    response=client.get('/api/errors').json()
    assert 'PW_POWER_RECOVERY' not in json.dumps(response)
    assert monitor.power_recovery.snapshot()['last_error']=='No RUNNING acknowledgement'


def test_service_requests_one_firmware_recovery_at_75_degrees_without_heater_commands(client,monkeypatch):
    monitor=client.app.state.monitor
    monitor.configure_power_recovery(PowerRecoveryConfig(enabled=True))
    state=report();monkeypatch.setattr(monitor.printer,'snapshot',lambda:deepcopy(state))
    calls=[];clock=[1000]
    monkeypatch.setattr('app.power_recovery.time.monotonic',lambda:clock[0])
    def command(action,dispatch=None,**kwargs):
        assert kwargs=={'isolated':True}
        dispatch(lambda:calls.append(action))
        return {'confirmed':True,'message':'Synthetic RUNNING confirmation'}
    monkeypatch.setattr(monitor.printer,'command',command)
    monitor.check_power_recovery();state['fresh']=False;monitor.check_power_recovery()
    state=report('PAUSE',session='after',code=POWER_LOSS_PROMPT);state.update(nozzle_temp=75,nozzle_target=0)
    for sample in range(10):
        clock[0]=1010+sample*10;state['report_meta']['progress_revision']=sample;monitor.check_power_recovery()
    assert monitor.power_recovery.snapshot()['attempted']
    assert calls==['resume']
    events=client.get('/api/events/history?source=power_recovery').json()['items']
    event=next(event for event in events if event['payload']['history']['action']=='resume')
    assert event['payload']['history']['print']['nozzle_temp']==75
    assert event['payload']['history']['evidence']['saved_heater_targets']['nozzle']==220

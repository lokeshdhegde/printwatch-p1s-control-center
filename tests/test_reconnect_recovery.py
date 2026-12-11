"""Power-restore regressions use fake MQTT reports; no printer/network access."""
import json
from types import SimpleNamespace

import pytest

from app.config import PowerRecoveryConfig
from app.diagnostics import ErrorCenter
from app.power_recovery import PowerRecovery
from app.printer import BambuPrinter
from app.recovery_protocol import POWER_LOSS_PROMPT
from test_power_recovery import report


HEAD_FAULT={'attr':0x05000300,'code':0x00010002}
OK=SimpleNamespace(is_failure=False)


def mqtt_client():
    return SimpleNamespace(subscribe=lambda *a,**k:None,publish=lambda *a,**k:None)


def receive(printer,raw,**options):
    printer._on_message(printer.client,None,SimpleNamespace(payload=json.dumps({'print':raw}),**options))


def reconnect(printer):
    printer._on_disconnect(printer.client,None,None,OK,None)
    printer._on_connect(printer.client,None,None,OK,None)


def test_reconnect_cannot_relabel_cached_fault_job_or_progress_as_current(tmp_path):
    printer=BambuPrinter();printer.client=mqtt_client();printer.connected=True
    raw=report()['telemetry']['reported'];raw.update(job_id='OLD',hms=[HEAD_FAULT])
    receive(printer,raw)
    before=printer.snapshot();assert before['telemetry']['health']['hms']
    reconnect(printer)
    empty=printer.snapshot()
    assert not empty['fresh'] and empty['progress'] is None
    assert empty['report_meta']['session']!=before['report_meta']['session']
    assert not empty['telemetry']['health']['reported']
    # Boot can report state/progress before it reports health or job identity.
    receive(printer,{'gcode_state':'PAUSE','mc_percent':42,'print_error':POWER_LOSS_PROMPT})
    after=printer.snapshot()
    assert after['fresh'] and after['telemetry']['health']['hms']==[]
    assert not after['telemetry']['health']['hms_reported']
    assert 'job_id' not in after['telemetry']['reported']
    assert 'hms' not in after['report_meta']['field_ages']


def test_retained_boot_status_cannot_authorize_recovery_or_recreate_fault():
    printer=BambuPrinter();printer.client=mqtt_client();printer.connected=True
    raw=report('PAUSE',code=POWER_LOSS_PROMPT)['telemetry']['reported'];raw['hms']=[HEAD_FAULT]
    receive(printer,raw,retain=True)
    assert not printer.snapshot()['fresh'] and not printer.report
    receive(printer,raw,retain=False)
    assert printer.snapshot()['fresh'] and printer.report['hms']==[HEAD_FAULT]


def test_one_manual_resume_after_reconnect_uses_empty_current_job_id():
    printer=BambuPrinter();printer.client=mqtt_client();printer.connected=True
    raw=report()['telemetry']['reported'];raw['job_id']='old-job'
    receive(printer,raw);reconnect(printer)
    receive(printer,report('PAUSE',code=POWER_LOSS_PROMPT)['telemetry']['reported'])
    sent=[]
    def publish(topic,payload,qos):
        sent.append(json.loads(payload))
        receive(printer,{'gcode_state':'RUNNING','print_error':0})
        return SimpleNamespace(rc=0,wait_for_publish=lambda timeout:None,is_published=lambda:True)
    printer.client.publish=publish
    result=printer.command('resume')
    assert result['confirmed'] and len(sent)==1
    command=sent[0]['print'];command.pop('sequence_id')
    assert command=={'command':'resume','err':str(POWER_LOSS_PROMPT),'param':'reserve','job_id':''}


@pytest.mark.parametrize('change',['reconnect','running','stale'])
def test_resume_withdrawn_before_dispatch_if_connection_or_state_changes(change):
    printer=BambuPrinter();printer.client=mqtt_client();printer.connected=True
    receive(printer,report('PAUSE')['telemetry']['reported'])
    printer.client.publish=lambda *a,**k:pytest.fail('Changed context must not dispatch Resume')
    def dispatch(send):
        if change=='reconnect':printer.report_session='new-session'
        elif change=='running':receive(printer,{'gcode_state':'RUNNING'})
        else:printer.state_at=0
        return send()
    with pytest.raises(RuntimeError,match='withdrawn'):printer.command('resume',dispatch=dispatch)


def test_real_reconnect_and_transient_head_fault_can_recover_without_job_id(tmp_path,monkeypatch):
    clock=[1000.]
    monkeypatch.setattr('app.printer.time.monotonic',lambda:clock[0])
    printer=BambuPrinter();printer.client=mqtt_client();printer.connected=True
    value=PowerRecovery(tmp_path/'recovery');value.context('TEST',PowerRecoveryConfig(enabled=True))
    receive(printer,{**report()['telemetry']['reported'],'job_id':'old-job'})
    value.observe(printer.snapshot(),now=0,wall=1000)
    printer._on_disconnect(printer.client,None,None,OK,None)
    value.observe(printer.snapshot(),now=1,wall=1001)
    printer._on_connect(printer.client,None,None,OK,None)
    raw=report('PAUSE',code=POWER_LOSS_PROMPT)['telemetry']['reported'];raw['hms']=[HEAD_FAULT]
    receive(printer,raw)
    assert value.observe(printer.snapshot(),now=10,wall=1010) is None
    assert value.snapshot()['phase']=='blocked' and not value.data.get('manual_required')
    # A still-active fault must block, however long the boot takes.
    for tick in (20,40,80):
        clock[0]=1000+tick;receive(printer,raw)
        assert value.observe(printer.snapshot(),now=tick,wall=1000+tick) is None
    raw['hms']=[]
    for tick in (90,100,110):
        clock[0]=1000+tick;receive(printer,raw)
        request=value.observe(printer.snapshot(),now=tick,wall=1000+tick)
        if tick<110:assert request is None
    assert request['action']=='resume' and request['attempt']==1
    value.authorize(request,printer.snapshot())


def test_hms_incidents_keep_current_connection_evidence_and_do_not_reappear_from_cache(tmp_path):
    center=ErrorCenter(tmp_path/'errors')
    printer=BambuPrinter();printer.client=mqtt_client();printer.connected=True
    receive(printer,{'gcode_state':'PAUSE','hms':[HEAD_FAULT],'print_error':POWER_LOSS_PROMPT})
    center.observe_printer(printer.snapshot(),'TEST')
    head=next(i for i in center.list(center.scope('TEST')) if i['raw_code']=='0500030000010002')
    assert head['report_evidence']=={'session':printer.report_session,'field':'hms','revision':printer.report_field_revisions['hms']}
    receive(printer,{'hms':[]})
    center.observe_printer(printer.snapshot(),'TEST')
    assert not next(i for i in center.list(center.scope('TEST')) if i['id']==head['id'])['active']
    reconnect(printer)
    receive(printer,{'gcode_state':'PAUSE','print_error':POWER_LOSS_PROMPT})
    center.observe_printer(printer.snapshot(),'TEST')
    heads=[i for i in center.list(center.scope('TEST')) if i['raw_code']=='0500030000010002']
    assert len(heads)==1 and not heads[0]['active']

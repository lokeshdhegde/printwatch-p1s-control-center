from types import SimpleNamespace
import time

import numpy as np
import pytest
from PIL import Image

from app.bed_guard import BedGuard, compare_bed
from app.config import BedGuardConfig


def images():
    reference=np.random.default_rng(4).integers(50,190,(360,500,3),dtype=np.uint8)
    occupied=reference.copy();occupied[130:220,200:290]=[240,160,20]
    return Image.fromarray(reference),Image.fromarray(occupied)


def state(status,filename='part',layer=0,progress=0,stage=54):
    return {'fresh':True,'state':status,'filename':filename,'layer':layer,'layer_fresh':True,'progress':progress,
            'control':{'blocked':False},'telemetry':{'reported':{'stg_cur':stage},'health':{'issue_count':0}}}


@pytest.fixture
def guard(tmp_path,monkeypatch):
    clock=SimpleNamespace(now=100.)
    monkeypatch.setattr('app.bed_guard.time',SimpleNamespace(monotonic=lambda:clock.now,time=lambda:clock.now))
    instance=BedGuard(tmp_path)
    instance.context('TEST','camera-a',BedGuardConfig(enabled=True,resume_mode='auto',roi=[0,0,1,1],clear_frames=3,clear_seconds=5))
    yield instance,clock
    instance.close()


def tick(guard,clock,status,image=None,sequence=1,**values):
    return guard.observe(state(status),image=image,sequence=sequence,captured=clock.now,now=clock.now,monitoring=True,**values)


def held(guard,clock):
    empty,occupied=images()
    guard.calibrate(empty,state('IDLE'),'BED IS EMPTY')
    tick(guard,clock,'RUNNING',empty)
    tick(guard,clock,'FINISH',occupied,sequence=2)
    tick(guard,clock,'PREPARE',occupied,sequence=3)
    request=tick(guard,clock,'RUNNING',occupied,sequence=4)
    assert request and request['action']=='pause'
    guard.finish(request,{'confirmed':True})
    return empty,occupied


def test_visual_comparison_distinguishes_object_and_unknown_view():
    empty,occupied=images();reference=np.asarray(empty)
    assert compare_bed(reference,reference,2.5)['state']=='clear'
    assert compare_bed(reference,np.asarray(occupied),2.5)['state']=='occupied'
    blank=np.zeros_like(reference)
    assert compare_bed(reference,blank,2.5)['state']=='unknown'
    assert compare_bed(reference,np.roll(reference,160,axis=0),2.5)['state']=='unknown'
    # A small localized remaining part must not be called clear merely because
    # its footprint is below the aggregate changed-area threshold.
    small=reference.copy();small[160:190,240:270]=255
    assert compare_bed(reference,small,2.5)['state']!='clear'


def test_completed_part_pauses_once_metadata_changes_and_resume_do_not_repeat(guard):
    bed,clock=guard;empty,occupied=held(bed,clock)
    for i in range(3):assert tick(bed,clock,'PAUSE',occupied,sequence=10+i) is None
    renamed=state('RUNNING',filename='late-arriving-title')
    assert bed.observe(renamed,image=occupied,sequence=20,captured=clock.now,now=clock.now,monitoring=True) is None
    assert bed.snapshot()['pause_attempted']
    assert tick(bed,clock,'RUNNING',occupied,sequence=21) is None


def test_auto_resume_only_after_owned_pause_and_sustained_fresh_clear_frames(guard):
    bed,clock=guard;empty,occupied=held(bed,clock)
    clock.now+=1
    assert tick(bed,clock,'PAUSE',empty,sequence=10) is None
    clock.now+=3
    assert tick(bed,clock,'PAUSE',empty,sequence=11) is None
    clock.now+=3
    request=tick(bed,clock,'PAUSE',empty,sequence=12)
    assert request and request['action']=='resume'
    bed.authorize(request,state('PAUSE'),now=clock.now)
    bed.finish(request,{'confirmed':True})
    assert not bed.snapshot()['requires_clear'] and not bed.snapshot()['holding']
    assert tick(bed,clock,'RUNNING',empty,sequence=13) is None


def test_stale_duplicate_and_other_faults_never_authorize_resume(guard):
    bed,clock=guard;empty,occupied=held(bed,clock)
    for i in range(4):
        clock.now+=3
        assert bed.observe(state('PAUSE'),image=empty,sequence=i,captured=clock.now-8,now=clock.now,monitoring=True) is None
    assert bed.snapshot()['clear_frames']==0
    for i in range(4):
        clock.now+=3
        assert tick(bed,clock,'PAUSE',empty,sequence=30,other_fault=True) is None
    assert bed.snapshot()['clear_frames']==1
    for i in range(3):
        clock.now+=3
        assert tick(bed,clock,'PAUSE',empty,sequence=40+i,other_fault=True) is None
    clock.now+=1
    request=tick(bed,clock,'PAUSE',empty,sequence=44)
    assert request['action']=='resume'
    with pytest.raises(RuntimeError,match='another fault'):
        bed.authorize(request,state('PAUSE'),now=clock.now,other_fault=True)


def test_manual_mode_and_failed_pause_cannot_auto_resume(guard):
    bed,clock=guard;empty,occupied=held(bed,clock)
    bed.config.resume_mode='manual'
    for i in range(4):
        clock.now+=3
        assert tick(bed,clock,'PAUSE',empty,sequence=40+i) is None
    bed.config.resume_mode='auto';bed.owned_pause=False
    clock.now+=1
    assert tick(bed,clock,'PAUSE',empty,sequence=60) is None


def test_restart_keeps_latch_without_retry_or_automatic_resume(guard):
    bed,clock=guard;empty,occupied=held(bed,clock)
    tick(bed,clock,'PAUSE',occupied,sequence=9)
    restored=BedGuard(bed.root)
    try:
        restored.context('TEST','camera-a',bed.config)
        assert restored.snapshot()['holding'] and restored.snapshot()['pause_attempted']
        assert not restored.snapshot()['pause_confirmed']
        assert tick(restored,clock,'RUNNING',occupied,sequence=10) is None
    finally:restored.close()


def test_settings_withdraw_reserved_action_and_camera_change_invalidates_reference(guard):
    bed,clock=guard;empty,occupied=images()
    tick(bed,clock,'FINISH',occupied)
    request=tick(bed,clock,'RUNNING',occupied,sequence=2)
    bed.config.enabled=False
    with pytest.raises(RuntimeError,match='withdrawn'):bed.authorize(request,state('RUNNING'),now=clock.now)
    bed.finish(request,error='Withdrawn')
    bed.config.enabled=True
    bed.calibrate(empty,state('FINISH'),'BED IS EMPTY')
    bed.context('TEST','camera-b',bed.config)
    assert not bed.snapshot()['reference_ready']
    with pytest.raises(ValueError,match='Bed-clear guard'):bed.require_start_clear()


def test_baseline_requires_explicit_empty_confirmation_and_idle_printer(guard):
    bed,clock=guard;empty,_=images()
    with pytest.raises(ValueError):bed.calibrate(empty,state('IDLE'),'yes')
    with pytest.raises(ValueError):bed.calibrate(empty,state('RUNNING'),'BED IS EMPTY')
    bed.calibrate(empty,state('FINISH'),'BED IS EMPTY')
    assert bed.snapshot()['reference_ready'] and not bed.snapshot()['requires_clear']
    bed.require_start_clear()
    clock.now+=61
    with pytest.raises(ValueError):bed.require_start_clear()


def test_late_enable_does_not_retroactively_pause_normal_print(guard):
    bed,clock=guard
    request=bed.observe(state('RUNNING',layer=30,progress=20),now=clock.now,monitoring=True)
    assert request is None and not bed.snapshot()['holding']


def test_settings_api_preserves_credentials_and_requires_local_header(client,headers):
    monitor=client.app.state.monitor;monitor.settings.printer.access_code='KEEPCODE'
    assert client.put('/api/bed-guard/settings',json={'enabled':True}).status_code==403
    response=client.put('/api/bed-guard/settings',headers=headers,json={'enabled':True,'resume_mode':'manual'})
    assert response.status_code==200 and response.json()['settings']['enabled']
    assert monitor.settings.printer.access_code=='KEEPCODE'
    assert client.post('/api/bed-guard/clear',headers=headers,json={'confirm':'yes'}).status_code==422
    assert client.post('/api/bed-guard/reference',headers=headers,json={'confirm':'BED IS EMPTY'}).status_code==400


def test_local_print_start_blocks_before_dispatch_when_bed_is_unconfirmed(client,headers,monkeypatch):
    monitor=client.app.state.monitor
    client.put('/api/bed-guard/settings',headers=headers,json={'enabled':True})
    monkeypatch.setattr('app.printer_api.require_lan',lambda *a,**k:state('IDLE'))
    monkeypatch.setattr(monitor.print_files,'get',lambda *a:pytest.fail('Do not prepare or dispatch a job before the bed interlock passes'))
    response=client.post('/api/print-files/'+'a'*32+'/start',headers=headers,json={'confirm':'START PRINT'})
    assert response.status_code==400 and 'Bed-clear guard' in response.text


def test_service_guard_can_pause_before_first_layer_independently_of_failure_auto_arm(client,headers,monkeypatch):
    monitor=client.app.state.monitor;calls=[];status=state('FINISH')
    client.put('/api/bed-guard/settings',headers=headers,json={'enabled':True})
    monitor.running=True;monitor.armed=False
    monkeypatch.setattr(monitor.printer,'snapshot',lambda:dict(status))
    def command(action,dispatch=None):
        send=lambda:calls.append(action)
        dispatch(send) if dispatch else send()
        status['state']='PAUSE' if action=='pause' else 'RUNNING'
        return {'confirmed':True,'message':'Printer confirmed PAUSE.'}
    monkeypatch.setattr(monitor.printer,'command',command)
    monitor.check_bed_guard()
    status.update(state('RUNNING',layer=0))
    monitor.check_bed_guard();monitor.check_bed_guard()
    assert calls==['pause']
    assert monitor.settings.detection.first_layer_guard and not monitor.armed
    status['state']='PAUSE'
    assert client.post('/api/printer/command',headers=headers,json={'action':'resume'}).status_code==400
    # Explicit empty-bed confirmation permits normal manual resume.
    response=client.post('/api/printer/command',headers=headers,json={'action':'resume','confirm':'BED IS EMPTY'})
    assert response.status_code==200 and calls==['pause','resume']
    monitor.running=False


def test_late_task_metadata_and_manual_panel_resume_cannot_create_a_second_pause(guard):
    bed,clock=guard;empty,occupied=held(bed,clock)
    update=state('PAUSE',filename='actual-file.gcode.3mf')
    update['telemetry']['reported']={'task_id':'123','subtask_id':'456','gcode_file':'Metadata/plate_1.gcode'}
    assert bed.observe(update,image=occupied,sequence=50,captured=clock.now,now=clock.now,monitoring=True) is None
    assert bed.snapshot()['pause_confirmed']
    update['state']='RUNNING'
    assert bed.observe(update,image=occupied,sequence=51,captured=clock.now,now=clock.now,monitoring=True) is None
    assert not bed.snapshot()['holding']
    assert bed.snapshot()['pause_attempted']


def test_reference_api_is_fresh_local_and_does_not_issue_print_commands(client,headers,monkeypatch):
    monitor=client.app.state.monitor;empty,_=images()
    monkeypatch.setattr(monitor.printer,'snapshot',lambda:state('FINISH'))
    monkeypatch.setattr(monitor.printer,'command',lambda *a,**k:pytest.fail('Saving a bed reference must not move/heat/control the printer'))
    monkeypatch.setattr(monitor.camera,'latest',lambda:(empty,1,time.monotonic()))
    monitor.running=True
    response=client.post('/api/bed-guard/reference',headers=headers,json={'confirm':'BED IS EMPTY'})
    assert response.status_code==200 and response.json()['reference_ready']
    image=client.get('/api/bed-guard/reference.png')
    assert image.status_code==200 and image.content.startswith(b'\x89PNG')
    monitor.running=False


def test_idle_and_finished_states_never_compare_camera_frames(guard,monkeypatch):
    bed,clock=guard;empty,occupied=images()
    bed.calibrate(empty,state('IDLE'),'BED IS EMPTY');clock.now+=61
    monkeypatch.setattr('app.bed_guard.compare_bed',lambda *a:pytest.fail('Idle/completed bed guard must not compare frames'))
    for status in ['IDLE','FINISH','FINISH','IDLE','FAILED']:
        assert not bed.needs_frame(state(status))
        assert tick(bed,clock,status,occupied,sequence=int(clock.now)) is None
        clock.now+=5
    assert bed.snapshot()['check_state']=='idle' and not bed.snapshot()['checking']


def test_new_external_job_checks_one_frame_then_stops_for_the_job(guard,monkeypatch):
    bed,clock=guard;empty,occupied=images();calls=[]
    bed.calibrate(empty,state('IDLE'),'BED IS EMPTY');clock.now+=61
    real_compare=compare_bed
    monkeypatch.setattr('app.bed_guard.compare_bed',lambda *args:(calls.append(True),real_compare(*args))[1])
    assert bed.needs_frame(state('PREPARE'))
    assert tick(bed,clock,'PREPARE',empty,sequence=1) is None
    assert bed.snapshot()['check_state']=='passed' and not bed.snapshot()['holding']
    for i,status in enumerate(['PREPARE','RUNNING','RUNNING','PAUSE','RUNNING']):
        assert not bed.needs_frame(state(status))
        assert tick(bed,clock,status,occupied,sequence=10+i) is None
    assert len(calls)==1
    tick(bed,clock,'FINISH',occupied,sequence=20)
    assert bed.needs_frame(state('PREPARE'))
    tick(bed,clock,'PREPARE',occupied,sequence=21)
    assert len(calls)==2 and bed.snapshot()['holding']


def test_local_start_checks_on_demand_and_never_uses_an_old_empty_frame(guard):
    bed,clock=guard;empty,occupied=images()
    bed.calibrate(empty,state('IDLE'),'BED IS EMPTY');clock.now+=61
    bed.check_start(state('IDLE'),image=empty,sequence=1,captured=clock.now,monitoring=True)
    bed.require_start_clear();assert bed.snapshot()['check_state']=='passed'
    clock.now+=6
    with pytest.raises(ValueError,match='Bed-clear guard'):
        bed.check_start(state('IDLE'),image=empty,sequence=1,captured=clock.now-6,monitoring=True)
    with pytest.raises(ValueError,match='Bed-clear guard'):
        bed.check_start(state('IDLE'),image=occupied,sequence=2,captured=clock.now,monitoring=True)
    assert bed.snapshot()['visual']['state']=='occupied'
    bed.manual_clear(state('IDLE'),'BED IS EMPTY')
    bed.check_start(state('IDLE'))


@pytest.mark.parametrize('layer,progress,stage',[(1,0,54),(0,1,54),(0,0,0),(0,0,13),(0,0,None)])
def test_no_check_or_pause_after_first_layer_or_ambiguous_purge_boundary(guard,layer,progress,stage,monkeypatch):
    bed,clock=guard;empty,occupied=images()
    bed.calibrate(empty,state('IDLE'),'BED IS EMPTY');clock.now+=61
    update=state('RUNNING',layer=layer,progress=progress,stage=stage)
    monkeypatch.setattr('app.bed_guard.compare_bed',lambda *a:pytest.fail('No bed comparison once deposition may have begun'))
    assert not bed.needs_frame(update)
    assert bed.observe(update,image=occupied,sequence=1,captured=clock.now,monitoring=True) is None
    assert not bed.snapshot()['holding'] and bed.snapshot()['check_state']=='skipped'


def test_pending_pause_is_withdrawn_when_preparation_window_ends(guard):
    bed,clock=guard
    tick(bed,clock,'FINISH')
    request=tick(bed,clock,'RUNNING')
    assert request['action']=='pause'
    with pytest.raises(RuntimeError,match='pre-print preparation window'):
        bed.authorize(request,state('RUNNING',layer=1))


def test_manual_guard_pause_never_keeps_checking_and_auto_attempt_stops_reads(guard):
    bed,clock=guard;empty,occupied=held(bed,clock)
    bed.config.resume_mode='manual'
    assert not bed.needs_frame(state('PAUSE'))
    old_check=bed.snapshot()['check_age_seconds']
    clock.now+=1;tick(bed,clock,'PAUSE',empty,sequence=20)
    assert bed.snapshot()['clear_frames']==0 and bed.snapshot()['check_age_seconds']>old_check
    bed.config.resume_mode='auto'
    for i in range(3):
        clock.now+=3;request=tick(bed,clock,'PAUSE',empty,sequence=30+i)
    assert request['action']=='resume'
    bed.finish(request,error='Not confirmed')
    assert not bed.needs_frame(state('PAUSE'))


def test_service_does_not_even_fetch_bed_frames_while_idle_or_mid_print(client,headers,monkeypatch):
    monitor=client.app.state.monitor;status=state('IDLE')
    client.put('/api/bed-guard/settings',headers=headers,json={'enabled':True})
    monitor.running=True
    monkeypatch.setattr(monitor.printer,'snapshot',lambda:status)
    monkeypatch.setattr(monitor.camera,'latest',lambda:pytest.fail('Bed guard should not request a camera frame here'))
    monitor.check_bed_guard();monitor.check_bed_guard()
    status=state('RUNNING',layer=20,progress=10,stage=0)
    monitor.check_bed_guard();monitor.check_bed_guard()
    status=state('FINISH')
    monitor.check_bed_guard();monitor.check_bed_guard()
    monitor.running=False

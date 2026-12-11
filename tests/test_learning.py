import io
import json
import zipfile
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app.learning import Annotation, Box, LearningStore, dataset_digest, split_groups
from app.training import quality_gate


def example(store, index, group='print-a', label='normal'):
    image=Image.new('RGB',(320,240),(index%255,60,120))
    ImageDraw.Draw(image).rectangle((20+index%100,35,90+index%100,115),fill=(150,20+index%200,30))
    sample_id=store.capture(image,{'detections':[{'class':'spaghetti','confidence':.99}]},profile='p1s-main',source='video',session=group,at=index,force=True)
    boxes=[Box(box=[.2,.2,.6,.7])] if label=='failure' else []
    return store.annotate(sample_id,Annotation(label=label,print_group=group,boxes=boxes))


def ready_examples(store):
    for g,group in enumerate(['print-a','print-b','print-c']):
        for i in range(12):
            example(store,g*30+i,group,'failure' if i<6 else 'normal_first_layer')


def test_capture_keeps_original_pixels_and_predictions_never_become_labels(client):
    store=client.app.state.monitor.examples
    sample_id=store.capture(Image.new('RGB',(100,80),'red'),{'detections':[{'class':'spaghetti','confidence':.99,'box':[0,0,100,80]}]},profile='p1s-main',source='live',session='print-a',force=True)
    record=store.get(sample_id)
    assert record['label']=='pending' and record['boxes']==[] and not record['print_group']
    assert record['suggestions'][0]['confidence']==.99
    image=Image.open(store.root/'frames'/(sample_id+'.jpg'))
    assert image.getpixel((50,40))[0]>240 and image.getpixel((50,40))[1]<10


def test_rate_limit_captures_new_failure_signals_and_deduplicates_reviewed_frames(client):
    store=client.app.state.monitor.examples
    def save(index,at,result):
        return store.capture(Image.new('RGB',(80,80),(index,50,90)),result,profile='p1s-main',source='live',session='a',at=at)
    first=save(1,0,{})
    assert save(2,1,{}) is None
    assert save(3,1.1,{'detections':[{}]})  # new uncertain finding is collected immediately
    assert save(4,1.2,{'detections':[{}]}) is None
    assert save(5,1.3,{'detections':[{}],'possible_failure_count':1})
    store.annotate(first,Annotation(label='normal',print_group='one-print'))
    assert save(1,20,{})==first and store.get(first)['label']=='normal'


def test_human_annotations_require_boxes_and_valid_normalized_coordinates():
    with pytest.raises(ValueError): Annotation(label='failure',print_group='a')
    with pytest.raises(ValueError): Annotation(label='normal',print_group='a',boxes=[Box(box=[.1,.1,.9,.9])])
    with pytest.raises(ValueError): Box(box=[-.1,.1,.5,.5])
    with pytest.raises(ValueError): Box(box=[.5,.1,.1,.5])
    with pytest.raises(ValueError): Annotation(label='normal',print_group='../a')


def test_healthy_crop_does_not_label_a_failed_whole_frame_healthy(client):
    store=client.app.state.monitor.examples
    parent=example(store,1,label='failure')
    child=store.healthy_crop(parent['id'],[0,0,.5,.5],'normal_first_layer','print-a')
    assert child['label']=='normal_first_layer' and child['boxes']==[]
    assert (child['width'],child['height'])==(160,120)
    assert store.get(parent['id'])['label']=='failure'
    assert child['print_group']==parent['print_group']


def test_print_group_splits_prevent_neighbouring_frames_leaking_into_holdouts(client,tmp_path):
    store=client.app.state.monitor.examples
    ready_examples(store)
    rows=store.list('p1s-main',include_pending=False)
    splits=split_groups(rows)
    assert set(splits.values())=={'train','val','test'}
    assert store.stats('p1s-main')['can_train']
    manifest=store.snapshot('p1s-main',tmp_path/'snapshot')
    observed={}
    for split in ['train','val','test']:
        ids={p.stem for p in (tmp_path/'snapshot/images'/split).glob('*.jpg')}
        observed[split]=ids
        for row in rows:
            if row['id'] in ids:
                assert splits[row['print_group']]==split
                text=(tmp_path/'snapshot/labels'/split/(row['id']+'.txt')).read_text()
                assert bool(text)==(row['label']=='failure')
    assert not observed['train'] & observed['test'] and not observed['val'] & observed['test']
    assert manifest['digest']==dataset_digest(list(reversed(rows)))


def test_many_frames_from_one_video_are_not_enough_for_independent_testing(client):
    store=client.app.state.monitor.examples
    for index in range(36): example(store,index,label='failure' if index<18 else 'normal')
    assert not store.stats('p1s-main')['can_train']
    assert 'separate prints' in store.stats('p1s-main')['training_note']


def test_storage_limit_stops_capture_without_disarming_monitor(client,monkeypatch):
    monitor=client.app.state.monitor
    monkeypatch.setattr('app.learning.MAX_SAMPLES',0)
    monitor.armed=True
    assert monitor.collect_example(Image.new('RGB',(64,64)),{},source='live',session='a',force=True) is None
    assert monitor.armed and 'full' in monitor.examples.warning


def test_export_contains_only_reviewed_examples_and_no_camera_credentials(client,headers):
    monitor=client.app.state.monitor
    reviewed=example(monitor.examples,1)
    monitor.examples.capture(Image.new('RGB',(70,70)),{},profile='p1s-main',source='live',session='a',force=True)
    monitor.settings.camera.url='rtsp://private:secret@example.local/private'
    response=client.get('/api/learning/export')
    assert response.status_code==200
    with zipfile.ZipFile(io.BytesIO(response.content)) as zipped:
        manifest=zipped.read('manifest.json').decode()
        assert len(json.loads(manifest)['examples'])==1 and reviewed['id'] in manifest
        assert 'secret' not in manifest and 'rtsp' not in manifest
        assert len([n for n in zipped.namelist() if n.endswith('.jpg')])==1


def test_learning_mutations_keep_same_origin_and_local_header_requirements(client,headers):
    assert client.post('/api/learning/train',json={'epochs':1}).status_code==403
    assert client.put('/api/learning/settings',headers={**headers,'Origin':'https://evil.example'},json={'enabled':True}).status_code==403
    assert client.post('/api/learning/train',headers=headers,json={'epochs':1}).status_code==400
    assert client.get('/api/learning/examples/not-an-id/image.jpg').status_code==400


def test_rejected_candidates_cannot_change_detector_or_printer(client,headers,monkeypatch):
    monitor=client.app.state.monitor
    job_id='a'*32
    directory=monitor.training.root/job_id;directory.mkdir()
    (directory/'job.json').write_text(json.dumps({'id':job_id,'profile':'p1s-main','created_at':0,'status':'completed','can_activate':False}))
    monkeypatch.setattr(monitor.detector,'select_checkpoint',lambda *a:pytest.fail('Rejected candidate must not load'))
    monkeypatch.setattr(monitor.printer,'command',lambda *a:pytest.fail('Learning must never command a printer'))
    response=client.post(f'/api/learning/models/{job_id}/activate',headers=headers)
    assert response.status_code==400 and monitor.detector.checkpoint_version=='base'


def test_label_changes_invalidate_old_candidate_acceptance(client,headers,monkeypatch):
    monitor=client.app.state.monitor
    row=example(monitor.examples,1)
    digest=dataset_digest(monitor.examples.list('p1s-main',include_pending=False))
    job_id='b'*32;directory=monitor.training.root/job_id;directory.mkdir()
    (directory/'job.json').write_text(json.dumps({'id':job_id,'profile':'p1s-main','created_at':0,'status':'completed','can_activate':True,'dataset_digest':digest}))
    monitor.examples.annotate(row['id'],Annotation(label='normal_first_layer',print_group='print-a'))
    monkeypatch.setattr(monitor.detector,'select_checkpoint',lambda *a:pytest.fail('Stale candidate must not load'))
    assert client.post(f'/api/learning/models/{job_id}/activate',headers=headers).status_code==400


def test_gate_requires_improvement_and_rejects_new_false_alarms():
    baseline={'normal_count':6,'failure_count':6,'normal_false_positives':1,'failure_recall':.5,'extra_boxes':1}
    good={**baseline,'normal_false_positives':0,'failure_recall':1.,'extra_boxes':0}
    assert quality_gate(baseline,good)['passed']
    assert not quality_gate(good,good)['passed']
    assert not quality_gate(baseline,{**good,'normal_false_positives':1})['passed']
    assert not quality_gate(baseline,{**good,'failure_recall':.3})['passed']


def test_capture_is_disabled_when_user_turns_collection_off(client):
    monitor=client.app.state.monitor
    monitor.settings.learning.enabled=False
    assert monitor.collect_example(Image.new('RGB',(60,60)),{},source='live',session='a') is None
    assert monitor.examples.stats('p1s-main')['total']==0


def test_settings_save_preserves_learning_choices_in_older_clients(client,headers):
    monitor=client.app.state.monitor
    monitor.settings.learning.enabled=False
    values=client.get('/api/state').json()['settings'];values.pop('learning')
    assert client.put('/api/settings',headers=headers,json=values).status_code==200
    assert not monitor.settings.learning.enabled


def passing_job(monitor, job_id='c'*32):
    import hashlib
    example(monitor.examples,1)
    directory=monitor.training.root/job_id;directory.mkdir()
    raw=b'local test checkpoint'
    (directory/'candidate.pt').write_bytes(raw)
    job={'id':job_id,'profile':'p1s-main','created_at':0,'status':'completed','can_activate':True,
         'dataset_digest':dataset_digest(monitor.examples.list('p1s-main',include_pending=False)),
         'settings':monitor.settings.detection.model_dump(),'camera_fingerprint':monitor.camera_fingerprint(),
         'sha256':hashlib.sha256(raw).hexdigest()}
    (directory/'job.json').write_text(json.dumps(job))
    return job


def test_checked_candidate_activation_and_base_rollback_never_arm_or_command_printer(client,headers,monkeypatch):
    monitor=client.app.state.monitor
    job=passing_job(monitor)
    def select(path,sha,version,settings):
        monitor.detector.checkpoint=Path(path);monitor.detector.checksum=sha;monitor.detector.checkpoint_version=version
    monkeypatch.setattr(monitor.detector,'select_checkpoint',select)
    monkeypatch.setattr(monitor.printer,'command',lambda *a:pytest.fail('Model selection must not command a printer'))
    monitor.armed=True
    assert client.post(f'/api/learning/models/{job["id"]}/activate',headers=headers).status_code==200
    assert monitor.detector.checkpoint_version==job['id'] and not monitor.armed
    assert (monitor.examples.root/'active.json').exists()
    assert client.post('/api/learning/models/base/activate',headers=headers).status_code==200
    assert monitor.detector.checkpoint_version=='base' and not (monitor.examples.root/'active.json').exists()


def test_changed_camera_or_threshold_cannot_reuse_an_old_pass(client,headers,monkeypatch):
    monitor=client.app.state.monitor;job=passing_job(monitor)
    monitor.settings.detection.confidence=.7
    monkeypatch.setattr(monitor.detector,'select_checkpoint',lambda *a:pytest.fail('Settings changed since evaluation'))
    assert client.post(f'/api/learning/models/{job["id"]}/activate',headers=headers).status_code==400


def test_tampered_active_candidate_falls_back_to_original(client):
    monitor=client.app.state.monitor;job=passing_job(monitor)
    (monitor.examples.root/'active.json').write_text(json.dumps({'id':job['id'],'profile':'p1s-main'}))
    (monitor.training.root/job['id']/'candidate.pt').write_bytes(b'changed')
    monitor.training.restore('p1s-main',monitor.camera_fingerprint())
    assert monitor.detector.checkpoint_version=='base' and monitor.training.warning


def test_failed_checkpoint_load_restores_previous_in_memory_detector(client,tmp_path):
    monitor=client.app.state.monitor
    old=(monitor.detector.checkpoint,monitor.detector.checkpoint_version,monitor.detector.status)
    with pytest.raises(RuntimeError):monitor.detector.select_checkpoint(tmp_path/'missing.pt','abc','bad',monitor.settings.detection)
    assert (monitor.detector.checkpoint,monitor.detector.checkpoint_version,monitor.detector.status)==old


def test_training_and_video_workloads_share_the_cross_instance_lock(client):
    import fcntl
    monitor=client.app.state.monitor
    with (monitor.videos.root/'active.lock').open('a+b') as lease:
        fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with pytest.raises(ValueError,match='Another video or training'):
            monitor.training.start('p1s-main',monitor.settings.detection,epochs=1)
    assert monitor.training.process is None

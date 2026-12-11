import io
import json
import threading
import time
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from app.config import DetectionConfig
from app.detector import jpeg
from app.videos import VideoJobs, is_video_header


@pytest.fixture
def clip(tmp_path):
    path = tmp_path / "test.mp4"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 10, (320,240))
    assert writer.isOpened()
    for index in range(30):
        frame = np.full((240,320,3),45,dtype=np.uint8)
        cv2.rectangle(frame,(20+index*2,70),(110+index*2,155),(100,180,120),2)
        writer.write(frame)
    writer.release()
    return path.read_bytes()


def stub_detector(monitor, monkeypatch):
    calls = []
    def predict(image, settings):
        calls.append(image.size)
        found = len(calls) % 2 == 0
        result = {"detections":[{"class":"spaghetti","confidence":.9,"box":[10,10,80,80]}] if found else [],
                  "scores":{"spaghetti":.9 if found else 0,"stringing":0,"zits":0}, "count":int(found),
                  "width":image.width,"height":image.height,"inference_ms":1}
        return result,jpeg(image)
    monkeypatch.setattr(monitor.detector,"predict",predict)
    monkeypatch.setattr(monitor.printer,"command",lambda *args,**kwargs: pytest.fail("Video tests must never run printer commands"))
    return calls


def wait_job(client, job_id):
    deadline = time.monotonic()+15
    while time.monotonic()<deadline:
        result=client.get(f"/api/videos/{job_id}").json()
        if result["status"] in {"completed","cancelled","failed","interrupted"}:
            client.app.state.monitor.videos.thread.join(timeout=5)
            return result
        time.sleep(.02)
    pytest.fail("Video test did not finish")


def test_file_video_analysis_sampling_exports_and_printer_isolation(client,headers,clip,monkeypatch):
    monitor=client.app.state.monitor
    calls=stub_detector(monitor,monkeypatch)
    monitor.armed=True
    response=client.post('/api/videos/upload',headers=headers,files={'file':('print.mp4',clip,'video/mp4')},data={'sample_fps':'2','confidence':'.7'})
    assert response.status_code==202,response.text
    job=wait_job(client,response.json()['id'])
    assert job['status']=='completed',job
    assert len(calls)==job['frames_checked']==6
    assert job['positive_frames']==3
    assert job['class_counts']['spaghetti']==3
    assert [frame['time_seconds'] for frame in job['timeline']]==[0,.5,1,1.5,2,2.5]
    assert job['confidence']==.7 and job['printer_actions'] is False
    assert monitor.armed is True and not monitor.policy.latched
    assert client.get(job['preview_url']).status_code==200
    exported=client.get(job['result_url']).json()
    assert len(exported['frames'])==6 and exported['frames'][1]['detections'][0]['class']=='spaghetti'
    assert not (monitor.videos.root/job['id']/'input.video').exists()
    assert job['video_url'],job
    assert client.get(job['video_url'],headers={'Range':'bytes=0-127'}).status_code==206
    capture=cv2.VideoCapture(str(monitor.videos.root/job['id']/'annotated.mp4'))
    assert capture.isOpened() and capture.get(cv2.CAP_PROP_FRAME_COUNT)==6
    capture.release()
    assert client.get('/api/events').json()[0]['kind']=='video'


@pytest.mark.parametrize('filename,raw',[('video.mp4',b'not a video'),('video.mp4',b'#EXTM3U\nhttps://example.com/stream'),('video.txt',b'\0\0\0\x20ftypisom')])
def test_invalid_files_and_playlists_are_rejected(client,headers,filename,raw):
    response=client.post('/api/videos/upload',headers=headers,files={'file':(filename,raw,'video/mp4')})
    assert response.status_code==400
    assert not client.app.state.monitor.videos.active


def test_upload_limit_cleans_up_reserved_job(client,headers,clip,monkeypatch):
    monkeypatch.setattr('app.video_api.MAX_VIDEO_BYTES',32)
    response=client.post('/api/videos/upload',headers=headers,files={'file':('test.mp4',clip,'video/mp4')})
    assert response.status_code==400
    jobs=client.app.state.monitor.videos
    assert not jobs.active
    assert not list(jobs.root.glob('*/input.video'))


def test_video_does_not_interrupt_live_printer_monitoring(client,headers,clip,monkeypatch):
    monitor=client.app.state.monitor
    monitor.running=True
    response=client.post('/api/videos/upload',headers=headers,files={'file':('test.mp4',clip,'video/mp4')})
    assert response.status_code==400 and monitor.running
    assert not monitor.videos.active
    monitor.running=False


def test_cancel_produces_partial_result_without_printer_actions(client,headers,clip,monkeypatch):
    monitor=client.app.state.monitor
    entered,release=threading.Event(),threading.Event()
    def predict(image,settings):
        entered.set(); release.wait(5)
        return {'detections':[],'scores':{},'count':0,'width':image.width,'height':image.height,'inference_ms':1},jpeg(image)
    monkeypatch.setattr(monitor.detector,'predict',predict)
    response=client.post('/api/videos/upload',headers=headers,files={'file':('test.mp4',clip,'video/mp4')})
    assert response.status_code==202
    job_id=response.json()['id']
    try:
        assert entered.wait(2)
        assert client.post(f'/api/videos/{job_id}/stop',headers=headers).status_code==200
    finally:
        release.set()
    result=wait_job(client,job_id)
    assert result['status']=='cancelled' and result['frames_checked']==1
    assert result['stopped_early'] and result['printer_actions'] is False


def test_stream_frames_are_sampled_and_url_credentials_are_not_saved(client,headers,monkeypatch):
    monitor=client.app.state.monitor
    stub_detector(monitor,monkeypatch)
    used=[]
    class FakeCamera:
        sequence=0
        def start(self,source,printer):
            used.append(source.url)
        def latest(self):
            self.sequence+=1
            if self.sequence==3:
                monitor.videos.stop_event.set()
            return Image.new('RGB',(320,240),'#405644'),self.sequence,time.monotonic()
        def stop(self):
            pass
    monkeypatch.setattr('app.videos.Camera',FakeCamera)
    response=client.post('/api/videos/stream',headers=headers,json={'url':'rtsp://user:private-camera-code@127.0.0.1:554/test','duration_seconds':5,'sample_fps':5})
    assert response.status_code==202
    job=wait_job(client,response.json()['id'])
    assert job['status']=='completed' and job['frames_checked']==2,job
    assert used
    assert 'private-camera-code' not in json.dumps(job)
    exported=client.get(job['result_url']).text
    assert 'private-camera-code' not in exported and 'rtsp://' not in exported
    assert job['printer_actions'] is False


def test_stream_file_scheme_is_rejected(client,headers):
    response=client.post('/api/videos/stream',headers=headers,json={'url':'file:///etc/passwd'})
    assert response.status_code==422


def test_video_jobs_are_exclusive_across_app_instances(client):
    monitor=client.app.state.monitor
    first=monitor.videos
    job_id=first.reserve('file','test.mp4',DetectionConfig(),2)
    path=first.root/job_id/'input.video'
    path.write_bytes(b'original upload')
    second=VideoJobs(monitor.detector,monitor.store)
    assert path.exists(), 'Another process must not delete an active upload'
    with pytest.raises(ValueError,match='Another app instance'):
        second.reserve('file','second.mp4',DetectionConfig(),2)
    first.fail_upload(job_id,'test complete')
    second.close()


def test_live_monitor_cannot_start_during_video_analysis(client):
    monitor=client.app.state.monitor
    job_id=monitor.videos.reserve('file','test.mp4',DetectionConfig(),2)
    with pytest.raises(ValueError,match='video test'):
        monitor.start()
    monitor.videos.fail_upload(job_id,'test complete')


def test_video_raw_upload_and_unknown_paths_are_not_exposed(client):
    assert client.get('/api/videos/not-a-job').status_code==404
    assert client.get('/api/videos/'+'a'*32+'/annotated.mp4').status_code==404
    assert client.get('/api/videos/'+'a'*32+'/input.video').status_code in {404,422}


def test_video_endpoints_require_same_origin_header(client,clip):
    response=client.post('/api/videos/upload',files={'file':('test.mp4',clip,'video/mp4')})
    assert response.status_code==403

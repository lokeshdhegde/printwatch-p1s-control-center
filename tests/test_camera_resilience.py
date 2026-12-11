import socket
import struct
import threading
from types import SimpleNamespace

import pytest
from PIL import Image

from app.camera import Camera, read_exact, FRAME_STALL_SECONDS
from app.config import CameraConfig, PrinterConfig
from app.detector import jpeg


def test_timed_out_partial_packets_resume_without_discarding_bytes(monkeypatch):
    clock=SimpleNamespace(now=100.)
    monkeypatch.setattr('app.camera.time',SimpleNamespace(monotonic=lambda:clock.now))
    fragments=iter([b'ab',socket.timeout('gap'),b'cd',socket.timeout('gap'),b'ef'])
    def receive(count):
        clock.now+=1;value=next(fragments)
        if isinstance(value,Exception):raise value
        return value
    assert read_exact(SimpleNamespace(recv=receive),6,threading.Event())==b'abcdef'


def test_a_real_stall_is_bounded_and_stop_interrupts_the_retry(monkeypatch):
    clock=SimpleNamespace(now=100.)
    monkeypatch.setattr('app.camera.time',SimpleNamespace(monotonic=lambda:clock.now))
    def receive(count):clock.now+=1;raise socket.timeout('gap')
    with pytest.raises(TimeoutError,match='complete frame'):
        read_exact(SimpleNamespace(recv=receive),16,threading.Event())
    assert clock.now==100+FRAME_STALL_SECONDS
    stop=threading.Event()
    def cancelled(count):stop.set();raise socket.timeout('gap')
    with pytest.raises(InterruptedError):read_exact(SimpleNamespace(recv=cancelled),16,stop)


def test_header_and_jpeg_timeouts_do_not_reconnect_or_corrupt_the_stream(monkeypatch):
    camera=Camera();camera.printer=PrinterConfig(host='192.168.1.10',access_code='TESTCODE')
    clock=SimpleNamespace(now=100.)
    monkeypatch.setattr('app.camera.time',SimpleNamespace(monotonic=lambda:clock.now))
    payload=jpeg(Image.new('RGB',(64,64)))
    header=struct.pack('<I12x',len(payload))
    chunks=iter([header[:5],socket.timeout('gap'),header[5:],payload[:20],socket.timeout('gap'),payload[20:]])
    calls=[]
    class Connection:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def settimeout(self,value):calls.append(('timeout',value))
        def sendall(self,value):calls.append(('auth',len(value)))
        def recv(self,count):
            clock.now+=1;value=next(chunks)
            if isinstance(value,Exception):raise value
            return value
    connection=Connection()
    def connect(*args,**kwargs):calls.append(('connect',True));return connection
    monkeypatch.setattr('app.camera.socket.create_connection',connect)
    monkeypatch.setattr('app.camera.tls_context',lambda verify:SimpleNamespace(wrap_socket=lambda *a,**k:connection))
    push=camera.push
    def received(image,**kwargs):push(image,**kwargs);camera.stop_event.set()
    monkeypatch.setattr(camera,'push',received)
    camera._bambu()
    image,sequence,at=camera.latest()
    assert image.size==(64,64) and sequence==1 and at==101
    assert [kind for kind,_ in calls].count('connect')==1
    assert camera.reconnect_count==0 and camera.error is None
    assert camera.snapshot()['frame_age_seconds']==5


def test_payload_must_finish_within_the_shared_frame_deadline(monkeypatch):
    clock=SimpleNamespace(now=100.)
    monkeypatch.setattr('app.camera.time',SimpleNamespace(monotonic=lambda:clock.now))
    stream=SimpleNamespace(recv=lambda count:b'x'*count)
    assert read_exact(stream,16,threading.Event(),deadline=130)==b'x'*16
    clock.now=129
    def late(count):clock.now=131;return b'x'*count
    with pytest.raises(TimeoutError,match='complete frame'):
        read_exact(SimpleNamespace(recv=late),100,threading.Event(),deadline=130)


def test_successful_streaming_resets_backoff_instead_of_accumulating_disconnects(monkeypatch):
    camera=Camera();camera.source=CameraConfig(kind='bambu');waits=[];attempts=[]
    class Stop:
        def is_set(self):return len(waits)>=5
        def wait(self,seconds):waits.append(seconds)
    camera.stop_event=Stop()
    def stream():
        attempts.append(True)
        if len(attempts) in {3,4}:camera.push(Image.new('RGB',(64,64)))
        raise ConnectionError('Disconnected')
    monkeypatch.setattr(camera,'_bambu',stream)
    camera._run()
    assert waits==[1,2,1,1,2]
    assert camera.reconnect_count==5


def test_transient_reconnect_status_does_not_raise_outage_until_frames_are_stale(monkeypatch):
    clock=SimpleNamespace(now=100.)
    monkeypatch.setattr('app.camera.time',SimpleNamespace(monotonic=lambda:clock.now))
    camera=Camera();camera.worker=SimpleNamespace(is_alive=lambda:True)
    camera.push(Image.new('RGB',(64,64)));camera.error='Disconnected'
    clock.now=105
    assert camera.snapshot()['fresh'] and camera.snapshot()['error'] is None
    assert camera.snapshot()['connection_state']=='reconnecting'
    clock.now=111
    assert not camera.snapshot()['fresh'] and camera.snapshot()['error']=='Disconnected'
    camera.push(Image.new('RGB',(64,64)),captured=clock.now-12)
    assert not camera.snapshot()['fresh'], 'A slow partial frame must not be re-labelled fresh when decoding finishes'
    camera.push(Image.new('RGB',(64,64)))
    assert camera.snapshot()['fresh'] and camera.snapshot()['connection_state']=='live'

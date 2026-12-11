import io
import threading
import time
import zipfile
from types import SimpleNamespace

from PIL import Image

from app.config import DetectionConfig, load_settings
from app.current_preview import RemoteArchive, extract_thumbnail


def test_auto_arm_preference_saves_live_without_reconnecting(client, headers, monkeypatch):
    monitor = client.app.state.monitor
    monitor.running = True
    monitor.armed = True
    def unexpected(*args):
        raise AssertionError('Changing automatic arming must not connect or send commands')
    monkeypatch.setattr(monitor.printer, 'command', unexpected)
    monkeypatch.setattr(monitor.printer, 'connect', unexpected)
    assert DetectionConfig().auto_arm is True
    assert client.put('/api/auto-arm', json={'enabled':False}).status_code == 403
    assert client.put('/api/auto-arm', headers=headers, json={'enabled':False}).status_code == 200
    assert not monitor.armed and not load_settings().detection.auto_arm
    assert client.put('/api/auto-arm', headers=headers, json={'enabled':True}).status_code == 200
    assert load_settings().detection.auto_arm
    assert monitor.running
    monitor.running = False


def test_auto_arm_guards_latch_and_new_job(client):
    monitor = client.app.state.monitor
    status = {'fresh':True, 'state':'RUNNING', 'filename':'one', 'layer':1, 'layer_fresh':True}
    monitor.printer = SimpleNamespace(snapshot=lambda:dict(status), command_lock=threading.Lock(), disconnect=lambda:None)
    monitor.camera = SimpleNamespace(snapshot=lambda:{'fresh':True}, stop=lambda:None)
    monitor.running = True
    monitor.result_at = time.monotonic()
    monitor.maybe_auto_arm()
    assert not monitor.armed
    status['layer'] = 4
    monitor.maybe_auto_arm()
    assert monitor.armed
    monitor.armed = False
    monitor.policy.latched = True
    monitor.maybe_auto_arm()
    assert not monitor.armed
    status['state'] = 'PAUSE'
    monitor.maybe_auto_arm()
    status['state'] = 'RUNNING'
    monitor.maybe_auto_arm()
    assert not monitor.armed, 'Resuming the same print must not clear its pause-attempt latch'
    status['filename'] = 'two'
    monitor.maybe_auto_arm()
    assert monitor.armed and not monitor.policy.latched
    monitor.armed = False
    monitor.settings.detection.auto_arm = False
    monitor.maybe_auto_arm()
    assert not monitor.armed
    monitor.settings.detection.auto_arm = True
    monitor.result_at = time.monotonic()-11
    monitor.maybe_auto_arm()
    assert not monitor.armed
    monitor.result_at = time.monotonic()
    with monitor.printer.command_lock:
        monitor.maybe_auto_arm()
        assert not monitor.armed
    monitor.running = False


def test_current_preview_reads_bounded_archive_ranges(monkeypatch):
    picture = io.BytesIO()
    Image.new('RGB',(30,20),'purple').save(picture,format='PNG')
    output = io.BytesIO()
    with zipfile.ZipFile(output,'w') as archive:
        archive.writestr('Metadata/plate_1.png',picture.getvalue())
        archive.writestr('Metadata/plate_1.gcode',b'; printing\n'*200000)
    data = output.getvalue()
    reads = []
    def read(config,path,start,length):
        reads.append(length)
        return data[start:start+length]
    monkeypatch.setattr('app.current_preview.read_range',read)
    remote = RemoteArchive(None,'/cache/current.3mf',len(data))
    result = extract_thumbnail(remote)
    assert Image.open(io.BytesIO(result)).size == (30,20)
    assert sum(reads)<len(data)/2


def test_preview_paths_are_restricted(client):
    assert client.get('/api/print-preview/not-a-cache-key.png').status_code == 404
    assert client.get('/api/print-preview/'+'a'*32+'.png').status_code == 404


def thumbnail_archive():
    picture=io.BytesIO()
    Image.new('RGB',(30,20),'purple').save(picture,format='PNG')
    output=io.BytesIO()
    with zipfile.ZipFile(output,'w') as archive:
        archive.writestr('Metadata/plate_1.png',picture.getvalue())
        archive.writestr('Metadata/plate_1.gcode',b'; printing\n'*100)
    return output.getvalue()


def test_small_printer_archive_needs_no_rest(monkeypatch):
    from app.current_preview import download_thumbnail
    data=thumbnail_archive();reads=[]
    def no_rest(config,path,start,length):
        assert start == 0, 'P1S rejects FTP REST with 502'
        reads.append(length)
        return data[:length]
    monkeypatch.setattr('app.current_preview.read_range',no_rest)
    result=download_thumbnail(None,'/actual.gcode.3mf',len(data),1)
    assert Image.open(io.BytesIO(result)).size == (30,20)
    assert reads == [len(data)]


def test_unsupported_rest_falls_back_to_regular_retr(monkeypatch):
    import ftplib
    from app.current_preview import download_thumbnail
    data=thumbnail_archive();commands=[]
    def unsupported(*args):raise ftplib.error_perm('502 REST unsupported')
    class Connection(io.BytesIO):
        def settimeout(self,value):pass
        def recv(self,length):return self.read(length)
    class FTP:
        def __init__(self,config):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def transfercmd(self,cmd,rest=None):
            assert rest is None
            commands.append(cmd)
            return Connection(data)
        def close(self):pass
    monkeypatch.setattr('app.current_preview.MAX_READ',32)
    monkeypatch.setattr('app.current_preview.read_range',unsupported)
    monkeypatch.setattr('app.current_preview.PrinterFTPS',FTP)
    result=download_thumbnail(None,'/actual.gcode.3mf',len(data),1)
    assert Image.open(io.BytesIO(result)).size == (30,20)
    assert commands == ['RETR /actual.gcode.3mf']

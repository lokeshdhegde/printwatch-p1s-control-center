import base64
import json
import time
from types import SimpleNamespace

import httpx
import pytest

from app.camera import Camera
from app.cloud import BambuCloud
from app.config import CameraConfig, PrinterConfig, load_settings
from app.credentials import CredentialStore
from app.discovery import matching_host
from app.printer import BambuPrinter


class MemoryKeyring:
    def __init__(self):
        self.values = {}
    def get_password(self, service, account):
        return self.values.get((service, account))
    def set_password(self, service, account, password):
        self.values[service, account] = password


def test_encrypted_vault_survives_restart_without_plaintext_secrets(tmp_path):
    keyring = MemoryKeyring()
    store = CredentialStore(tmp_path, keyring_backend=keyring)
    saved = {'account':'test@example.com', 'password':'secret-password', 'token':'secret-token'}
    store.save(saved)
    assert CredentialStore(tmp_path, keyring_backend=keyring).load() == saved
    assert all(value.encode() not in store.path.read_bytes() for value in saved.values())
    assert store.path.stat().st_mode & 0o777 == 0o600
    assert not (tmp_path/'credentials.key').exists()
    store.clear()
    assert store.load() == {}


def test_keychain_recovery_does_not_replace_existing_file_key(tmp_path):
    original = CredentialStore(tmp_path)
    original.save({'password':'remember-this'})
    recovered = CredentialStore(tmp_path, keyring_backend=MemoryKeyring())
    assert recovered.load() == {'password':'remember-this'}
    assert recovered.backend == 'private file'


def cloud_client(store, requests):
    claims = base64.urlsafe_b64encode(json.dumps({'username':'u_1234','exp':time.time()+3600}).encode()).decode().rstrip('=')
    token = 'header.'+claims+'.signature'
    def handler(request):
        requests.append(request)
        if request.url.path.endswith('/login'):
            return httpx.Response(200,json={'accessToken':token})
        return httpx.Response(200,json={'devices':[{'dev_id':'P1STEST','dev_access_code':'PRIVATECODE'}]})
    return BambuCloud(httpx.Client(transport=httpx.MockTransport(handler)),credential_store=store)


def test_cloud_remembers_session_and_password_but_signout_stays_signed_out(tmp_path):
    requests = []
    first = cloud_client(CredentialStore(tmp_path), requests)
    first.login('test@example.com','private-password','global')
    first.close()
    requests.clear()
    second = cloud_client(CredentialStore(tmp_path), requests)
    assert second.status()['authenticated']
    second.restore_online()
    assert len(requests) == 1 and requests[0].method == 'GET'
    assert second.remembered_password('test@example.com','global') == 'private-password'
    assert not second.remembered_password('another@example.com','global')
    public = json.dumps(second.status())
    assert all(secret not in public for secret in ['private-password','PRIVATECODE',second.token])
    second.logout()
    second.close()
    requests.clear()
    third = cloud_client(CredentialStore(tmp_path),requests)
    third.restore_online()
    assert not third.status()['authenticated'] and not requests
    assert third.status()['has_saved_password']
    third.logout(forget=True)
    third.close()
    assert CredentialStore(tmp_path).load() == {}


def test_partial_settings_keep_credentials_and_camera_edits_do_not_disconnect(client,headers,monkeypatch):
    monitor = client.app.state.monitor
    assert client.put('/api/settings',headers=headers,json={'printer':{'serial':'P1STEST','host':'192.168.1.25','access_code':'KEEPCODE'}}).status_code == 200
    disconnected = []
    monkeypatch.setattr(monitor.printer,'disconnect',lambda:disconnected.append(True))
    assert client.put('/api/settings',headers=headers,json={'camera':{'kind':'usb','usb_index':1,'browser_device_id':'my-device'}}).status_code == 200
    assert not disconnected
    restored = load_settings()
    assert restored.printer.host == '192.168.1.25'
    assert restored.printer.access_code == 'KEEPCODE'
    assert restored.camera.usb_index == 1
    assert restored.camera.browser_device_id == 'my-device'
    assert client.put('/api/settings',headers=headers,json={'printer':{'serial':'ANOTHER'}}).status_code == 200
    assert monitor.settings.printer.access_code == ''


def test_cloud_refresh_import_keeps_manual_ip_and_access_code(client,headers):
    monitor = client.app.state.monitor
    monitor.settings.printer = PrinterConfig(serial='P1STEST',host='192.168.1.25',access_code='MANUALCODE')
    monitor.cloud.token = 'test-token'
    monitor.cloud.devices = [{'dev_id':'P1STEST','dev_access_code':'CLOUDCODE'}]
    response = client.post('/api/cloud/printers/select',headers=headers,json={'serial':'P1STEST'})
    assert response.status_code == 200
    assert monitor.settings.printer.host == '192.168.1.25'
    assert monitor.settings.printer.access_code == 'MANUALCODE'


def test_find_ip_saves_only_matching_printer_without_changing_cloud_mode(client,headers,monkeypatch):
    monitor = client.app.state.monitor
    monitor.settings.printer = PrinterConfig(connection_mode='cloud',serial='P1STEST',access_code='KEEPCODE')
    monkeypatch.setattr('app.service.discover_printer',lambda serial:'192.168.1.20' if serial=='P1STEST' else None)
    response = client.post('/api/camera/discover',headers=headers)
    assert response.status_code == 200
    assert load_settings().printer.host == '192.168.1.20'
    assert load_settings().printer.connection_mode == 'cloud'
    assert monitor.settings.printer.access_code == 'KEEPCODE'
    assert not monitor.armed


def test_discovery_rejects_other_printers_and_external_source_addresses():
    raw=b'NOTIFY * HTTP/1.1\r\nNT: urn:bambulab-com:device:3dprinter:1\r\nUSN: P1STEST\r\nLOCATION: http://untrusted.example\r\n\r\n'
    assert matching_host(raw,'192.168.1.25','P1STEST') == '192.168.1.25'
    assert matching_host(raw,'192.168.1.25','P1S') is None
    assert matching_host(raw,'8.8.8.8','P1STEST') is None
    assert matching_host(raw,'127.0.0.1','P1STEST') is None


def test_mac_usb_uses_avfoundation_and_explains_permission(monkeypatch):
    import cv2
    calls=[]
    capture=SimpleNamespace(isOpened=lambda:False,release=lambda:None)
    monkeypatch.setattr(cv2,'VideoCapture',lambda *args:(calls.append(args) or capture))
    monkeypatch.setattr('app.camera.sys',SimpleNamespace(platform='darwin'))
    monkeypatch.setattr('app.mac_camera.camera_permission',lambda:'denied')
    camera=Camera(); camera.source=CameraConfig(kind='usb')
    with pytest.raises(RuntimeError,match='macOS camera permission'):
        camera._opencv()
    assert calls == [(0,cv2.CAP_AVFOUNDATION)]
    assert camera.snapshot()['permission'] == 'denied'


def test_status_deltas_keep_known_state_fresh_without_confirming_commands(monkeypatch):
    clock=SimpleNamespace(now=100.)
    monkeypatch.setattr('app.printer.time',SimpleNamespace(monotonic=lambda:clock.now,time=lambda:100.))
    printer=BambuPrinter(); printer.connected=True; printer.client=object()
    def receive(report):printer._on_message(printer.client,None,SimpleNamespace(payload=json.dumps({'print':report})))
    receive({'command':'push_status','gcode_state':'RUNNING','layer_num':8})
    revision=printer.state_revision
    clock.now=140
    receive({'command':'push_status','mc_percent':27})
    assert printer.snapshot()['fresh']
    assert printer.state_revision == revision
    clock.now=225
    receive({'command':'push_status','nozzle_temper':220})
    assert not printer.snapshot()['fresh'], 'An explicit state must be refreshed at least every two minutes'
    receive({'command':'push_status','gcode_state':'PAUSE'})
    assert printer.snapshot()['fresh'] and printer.state_revision > revision


def test_periodic_refresh_only_requests_status():
    printer=BambuPrinter(); printer.connected=True; printer.config.serial='P1STEST'
    sent=[]
    printer.client=SimpleNamespace(publish=lambda topic,payload:sent.append((topic,json.loads(payload))))
    printer.request_status()
    assert sent == [('device/P1STEST/request',{'pushing':{'sequence_id':'0','command':'pushall'}})]


def test_saved_printer_auto_connects_and_camera_starts_disarmed(client,monkeypatch):
    monitor=client.app.state.monitor
    monitor.settings.printer=PrinterConfig(serial='P1STEST',host='192.168.1.25',access_code='SAVEDCODE')
    monitor.settings.camera=CameraConfig(kind='usb')
    monitor.settings.detection.engine='yolo'
    connected=[]; started=[]
    monkeypatch.setattr(monitor,'connect_printer',lambda:connected.append(True))
    monkeypatch.setattr(monitor,'start',lambda:started.append(True))
    monitor.maintain_connections()
    assert connected == [True] and started == [True]
    assert not monitor.armed
    monitor.stop()
    monitor.maintain_connections()
    assert started == [True], 'A deliberate stop must not immediately restart the camera'


def test_saved_password_can_be_used_without_returning_it_to_browser(client,headers,monkeypatch):
    monitor=client.app.state.monitor
    monitor.cloud._save({'account':'test@example.com','password':'saved-password','region':'global'})
    seen=[]
    monkeypatch.setattr(monitor.cloud,'login',lambda *args:(seen.append(args) or {'authenticated':True}))
    response=client.post('/api/cloud/login',headers=headers,json={'account':'test@example.com','region':'global','password':''})
    assert response.status_code == 200
    assert seen[0][1] == 'saved-password'
    assert 'saved-password' not in client.get('/api/state').text
    assert client.post('/api/cloud/login',headers=headers,json={'account':'other@example.com','region':'global','password':''}).status_code == 400


def test_connection_preferences_do_not_reset_detector_view_or_disconnect(client,headers,monkeypatch):
    monitor=client.app.state.monitor
    fingerprint=monitor.camera_fingerprint()
    disconnected=[]
    monkeypatch.setattr(monitor.printer,'disconnect',lambda:disconnected.append(True))
    response=client.put('/api/settings',headers=headers,json={'printer':{'auto_connect':False},'camera':{'auto_start':False}})
    assert response.status_code == 200
    assert monitor.camera_fingerprint() == fingerprint
    assert not disconnected


def test_cloud_connection_waits_for_login_then_restores_saved_printer(client,monkeypatch):
    monitor=client.app.state.monitor
    monitor.settings.printer=PrinterConfig(connection_mode='cloud',serial='P1STEST',host='192.168.1.25',access_code='SAVEDCODE')
    monitor.settings.detection.engine='yolo'
    events=[]
    monkeypatch.setattr(monitor,'connect_printer',lambda:events.append('connect'))
    monkeypatch.setattr(monitor,'start',lambda:events.append('camera'))
    monitor.maintain_connections()
    assert not events
    monitor.cloud.token='valid-test-session'
    monitor.maintain_connections()
    assert events == ['connect','camera']


def test_keychain_outage_never_creates_a_key_that_shadows_existing_vault(tmp_path):
    original_keyring=MemoryKeyring()
    original=CredentialStore(tmp_path,keyring_backend=original_keyring)
    original.save({'token':'existing-secret'})
    encrypted=original.path.read_bytes()
    class LockedKeyring:
        def get_password(self,*args):raise RuntimeError('Keychain locked')
    locked=CredentialStore(tmp_path,keyring_backend=LockedKeyring())
    assert locked.load()=={}
    assert not (tmp_path/'credentials.key').exists()
    with pytest.raises(RuntimeError,match='encryption key is unavailable'):
        locked.save({'token':'replacement'})
    assert original.path.read_bytes()==encrypted
    assert CredentialStore(tmp_path,keyring_backend=original_keyring).load()=={'token':'existing-secret'}


def test_missing_keychain_entry_does_not_replace_an_existing_vault(tmp_path):
    original_keyring=MemoryKeyring()
    original=CredentialStore(tmp_path,keyring_backend=original_keyring)
    original.save({'token':'preserve-me'})
    missing=MemoryKeyring()
    unavailable=CredentialStore(tmp_path,keyring_backend=missing)
    assert unavailable.load()=={} and not missing.values
    assert not (tmp_path/'credentials.key').exists()
    assert CredentialStore(tmp_path,keyring_backend=original_keyring).load()=={'token':'preserve-me'}

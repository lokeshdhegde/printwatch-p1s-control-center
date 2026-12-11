import ssl
from types import SimpleNamespace

import pytest

from app.config import PrinterConfig
from app.printer import BambuPrinter


def test_invalid_lan_code_is_explained_before_network_contact(monkeypatch):
    printer=BambuPrinter()
    monkeypatch.setattr('app.printer.mqtt.Client',lambda *a,**k:pytest.fail('Do not retry an invalid code over the network'))
    with pytest.raises(ValueError,match='6 characters.*8 characters'):
        printer.connect(PrinterConfig(host='192.168.1.10',serial='TESTP1S',access_code='ABC123'))
    assert printer.snapshot()['connection_error_kind']=='credentials'


def test_self_signed_tls_error_is_specific_and_keeps_verification_opt_in(monkeypatch):
    printer=BambuPrinter()
    class Client:
        def __init__(self,*args,**kwargs):pass
        def username_pw_set(self,*args):pass
        def tls_set_context(self,context):assert context.verify_mode==ssl.CERT_REQUIRED
        def reconnect_delay_set(self,*args):pass
        def connect(self,*args,**kwargs):raise ssl.SSLCertVerificationError('self signed')
        def disconnect(self):pass
        def loop_stop(self):pass
    monkeypatch.setattr('app.printer.mqtt.Client',Client)
    with pytest.raises(RuntimeError,match='self-signed'):
        printer.connect(PrinterConfig(host='192.168.1.10',serial='TESTP1S',access_code='TESTCODE',verify_tls=True))
    assert printer.snapshot()['connection_error_kind']=='certificate'
    assert printer.client is None and not printer.connected


def test_mqtt_auth_rejection_is_not_erased_by_disconnect():
    printer=BambuPrinter();client=object();printer.client=client
    class Rejection:
        is_failure=True
        value=135
        def __str__(self):return 'Not authorized'
    printer._on_connect(client,None,None,Rejection(),None)
    printer._on_disconnect(client,None,None,Rejection(),None)
    state=printer.snapshot()
    assert 'rejected MQTT login (Not authorized)' in state['error']
    assert state['connection_error_kind']=='credentials'


def test_pasted_code_whitespace_is_removed():
    assert PrinterConfig(access_code=' TESTCODE\n').access_code=='TESTCODE'


def test_saved_lan_reuses_settings_to_replace_stalled_mqtt_client(client, monkeypatch):
    monitor = client.app.state.monitor
    printer = monitor.printer
    config = PrinterConfig(host='192.168.1.10', serial='TESTP1S', access_code='TESTCODE')
    monitor.settings.printer = config
    printer.config = config
    printer.client = SimpleNamespace(disconnect=lambda: None, loop_stop=lambda: None)
    printer.connected = True
    printer.connected_at = 980
    monkeypatch.setattr('app.printer.time.monotonic', lambda: 1000)
    replacements = []
    monkeypatch.setattr(monitor, 'connect_printer', lambda: replacements.append(config))
    monitor.maintain_connections()
    assert not replacements
    printer.state_at = 939
    monitor.maintain_connections()
    assert replacements == [config]
    printer.connected = False
    monitor.maintain_connections()
    assert replacements == [config]
    monitor.next_connect_at = 0
    monitor.maintain_connections()
    assert replacements == [config, config]

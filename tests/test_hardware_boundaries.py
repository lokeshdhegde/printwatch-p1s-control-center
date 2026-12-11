import json
from types import SimpleNamespace

import pytest

from app.camera import read_exact
from app.printer import BambuPrinter


class NoStop:
    def is_set(self):
        return False


def test_fragmented_camera_packets_are_reassembled():
    fragments = iter([b"ab", b"c", b"def"])
    stream = SimpleNamespace(recv=lambda count: next(fragments))
    assert read_exact(stream, 6, NoStop()) == b"abcdef"


def test_closed_camera_socket_is_not_an_empty_frame():
    with pytest.raises(ConnectionError):
        read_exact(SimpleNamespace(recv=lambda count: b""), 16, NoStop())


def test_stale_printer_status_blocks_commands():
    printer = BambuPrinter()
    printer.connected = True
    printer.report = {"gcode_state": "RUNNING"}
    with pytest.raises(RuntimeError, match="stale"):
        printer.command("pause")


def test_pause_command_requires_fresh_state_confirmation(monkeypatch):
    printer = BambuPrinter()
    printer.connected = True
    printer.config.serial = "TESTSERIAL"
    printer.state_at = __import__("time").monotonic()
    printer.report = {"gcode_state": "RUNNING"}
    sent = []
    def publish(topic, payload, qos):
        sent.append(json.loads(payload))
        printer.report["gcode_state"] = "PAUSE"
        printer.state_revision += 1
        return SimpleNamespace(rc=0, wait_for_publish=lambda timeout: None, is_published=lambda: True)
    printer.client = SimpleNamespace(publish=publish)
    result = printer.command("pause")
    assert result["confirmed"] is True
    assert sent[0]["print"]["command"] == "pause"


def test_mqtt_delivery_alone_is_not_pause_confirmation(monkeypatch):
    printer = BambuPrinter()
    printer.connected = True
    printer.report = {"gcode_state": "RUNNING"}
    printer.state_at = 99
    clock = SimpleNamespace(now=100.)
    monkeypatch.setattr("app.printer.time", SimpleNamespace(monotonic=lambda: clock.now, time_ns=lambda: 1_000_000))
    monkeypatch.setattr(printer.condition, "wait", lambda **kwargs:setattr(clock,"now",clock.now+20))
    printer.client = SimpleNamespace(publish=lambda *args, **kwargs: SimpleNamespace(rc=0, wait_for_publish=lambda timeout: None, is_published=lambda: True))
    with pytest.raises(RuntimeError, match="did not confirm"):
        printer.command("pause")


def test_idle_printer_cannot_be_paused():
    printer = BambuPrinter()
    printer.connected = True
    printer.state_at = __import__("time").monotonic()
    printer.report = {"gcode_state": "IDLE"}
    with pytest.raises(ValueError, match="IDLE"):
        printer.command("pause")


def test_non_status_mqtt_messages_do_not_refresh_state_age():
    printer = BambuPrinter()
    client = object()
    printer.client = client
    printer._on_message(client, None, SimpleNamespace(payload=json.dumps({"print":{"nozzle_temper":205}})))
    assert printer.state_at == 0
    assert not printer.snapshot()["fresh"]


def test_dispatch_guard_can_withdraw_pending_command():
    printer = BambuPrinter()
    printer.connected = True
    printer.state_at = __import__("time").monotonic()
    printer.report = {"gcode_state": "RUNNING"}
    printer.client = SimpleNamespace(publish=lambda *args, **kwargs: pytest.fail("Withdrawn command was sent"))
    def withdraw(send):
        raise RuntimeError("withdrawn")
    with pytest.raises(RuntimeError, match="withdrawn"):
        printer.command("pause", dispatch=withdraw)


@pytest.mark.parametrize('action,mode',[('light_on','on'),('light_off','off')])
def test_light_payload_cannot_change_heaters_or_resume_a_job(action,mode):
    printer=BambuPrinter();printer.connected=True
    printer.state_at=__import__('time').monotonic()
    printer.report={'gcode_state':'PAUSE','nozzle_temper':75,'nozzle_target_temper':0}
    sent=[]
    def publish(topic,payload,qos):
        sent.append(json.loads(payload))
        return SimpleNamespace(rc=0,wait_for_publish=lambda timeout:None,is_published=lambda:True)
    printer.client=SimpleNamespace(publish=publish)
    printer.command(action)
    assert len(sent)==1 and set(sent[0])=={'system'}
    assert sent[0]['system']=={'sequence_id':sent[0]['system']['sequence_id'],'command':'ledctrl',
        'led_node':'chamber_light','led_mode':mode,'led_on_time':500,'led_off_time':500,'loop_times':0,'interval_time':0}
    assert printer.report['nozzle_target_temper']==0 and printer.report['gcode_state']=='PAUSE'

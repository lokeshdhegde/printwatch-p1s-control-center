from types import SimpleNamespace

import pytest
from PIL import Image

from app.config import DetectionConfig
from app.detector import jpeg


def run_monitor(monitor, monkeypatch, armed=True, printer_fresh=True, camera_fresh=True, layer=10, layer_fresh=True, auto_arm=False):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr("app.service.time", SimpleNamespace(monotonic=lambda: clock.now, time=lambda: clock.now))
    class ClockEvent:
        cycles = 0
        def set(self):
            self.cycles = 9
        def is_set(self):
            return self.cycles >= 9
        def wait(self, duration):
            self.cycles += 1
            clock.now += max(.5, duration)
    monitor.stop_event = ClockEvent()
    monitor.running = True
    monitor.armed = armed
    monitor.policy.reset(clock.now)
    monitor.settings.detection = DetectionConfig(auto_arm=auto_arm, interval_seconds=.5, consecutive_frames=2, minimum_seconds=1, warmup_seconds=0)
    calls = []
    def command(action, dispatch=None):
        def send():
            calls.append(action)
        dispatch(send) if dispatch else send()
        return {"message": "Printer confirmed PAUSE.", "confirmed": True}
    monitor.printer = SimpleNamespace(snapshot=lambda: {"fresh":printer_fresh,"state":"RUNNING","layer":layer,"layer_fresh":layer_fresh}, command=command, disconnect=lambda:None)
    monitor.camera = SimpleNamespace(snapshot=lambda:{"fresh":camera_fresh}, latest=lambda: (Image.new("RGB",(40,40)), monitor.stop_event.cycles, clock.now if camera_fresh else clock.now-20), stop=lambda:None)
    monitor.detector.predict = lambda *args: ({"detections":[{"class":"spaghetti","confidence":.99}],"count":1},jpeg(Image.new("RGB", (40,40))))
    monitor._loop()
    monitor.running = False
    return calls


def test_sustained_failure_pauses_once_then_disarms(client, monkeypatch):
    monitor = client.app.state.monitor
    assert run_monitor(monitor,monkeypatch) == ["pause"]
    assert not monitor.armed
    assert monitor.policy.latched
    assert any(e["title"] == "Auto-pause confirmed" for e in monitor.store.list())
    history=[e['payload']['history'] for e in reversed(monitor.store.list()) if e.get('payload',{}).get('history',{}).get('source')=='detection']
    assert [row['outcome'] for row in history]==['triggered','requested','confirmed']
    assert len({row['trigger_id'] for row in history})==1
    assert history[-1]['result']['confirmed'] is True
    evidence=history[0]['evidence']
    assert evidence['confidence']==.99 and evidence['threshold']==monitor.settings.detection.pause_confidence
    assert evidence['frames']>=evidence['required_frames'] and evidence['duration_seconds']>=evidence['minimum_seconds']
    assert history[0]['print']['layer']==10 and history[0]['reason']


def test_automatic_arming_pauses_only_once_per_latched_job(client, monkeypatch):
    monitor = client.app.state.monitor
    assert run_monitor(monitor, monkeypatch, armed=False, auto_arm=True) == ["pause"]
    assert not monitor.armed and monitor.policy.latched


@pytest.mark.parametrize("armed,printer_fresh,camera_fresh", [(False,True,True),(True,False,True),(True,True,False)])
def test_no_auto_pause_without_all_preconditions(client, monkeypatch, armed, printer_fresh, camera_fresh):
    monitor = client.app.state.monitor
    assert run_monitor(monitor,monkeypatch,armed,printer_fresh,camera_fresh) == []
    assert not monitor.armed
    if not armed and printer_fresh and camera_fresh:
        entry=next(e['payload']['history'] for e in monitor.store.list() if e.get('payload',{}).get('history',{}).get('source')=='detection')
        assert entry['outcome']=='recorded' and 'Auto-pause was disarmed.' in entry['evidence']['command_blockers']


def test_log_storage_failure_cannot_prevent_or_repeat_a_safety_pause(client,monkeypatch):
    monitor=client.app.state.monitor
    def fail(*args,**kwargs):raise OSError('disk full')
    monkeypatch.setattr(monitor.store,'add',fail)
    assert run_monitor(monitor,monkeypatch)==['pause']
    assert monitor.policy.latched and not monitor.armed
    assert 'could not be saved' in monitor.history_warning


@pytest.mark.parametrize("layer,layer_fresh", [(1,True),(3,True),(None,False),(10,False)])
def test_early_or_unknown_layer_never_pauses_even_with_a_high_scoring_finding(client, monkeypatch, layer, layer_fresh):
    monitor = client.app.state.monitor
    assert run_monitor(monitor, monkeypatch, layer=layer, layer_fresh=layer_fresh) == []
    assert not monitor.policy.latched
    assert monitor.policy_state["pause_blocked"]

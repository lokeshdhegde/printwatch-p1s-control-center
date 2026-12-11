
from PIL import Image
import pytest

from app.continuation import generator_available
from app.print_files import atomic_json
from test_continuation import sliced_archive


@pytest.mark.skipif(not generator_available(), reason="Pinned Layer Rescue is unavailable")
def test_confirmed_stop_saves_original_and_prepares_download(client, headers, monkeypatch):
    monitor = client.app.state.monitor
    printer = monitor.printer
    serial = "TEST-P1S"
    monitor.settings.printer.serial = serial
    identity, name, path = monitor.print_files.reserve("sample.gcode.3mf")
    sliced_archive(path)
    record = monitor.print_files.finish(identity, name, path)
    remote = f"/cache/printwatch_{identity}_aabb1234.gcode.3mf"
    record["staged"] = {"serial": serial, "path": remote}
    atomic_json(path.parent / "record.json", record)
    original = path.read_bytes()
    monitor.camera.push(Image.new("RGB", (8, 8)))
    state = {
        "fresh": True, "layer_fresh": True, "state": "RUNNING", "layer": 2, "total_layers": 3,
        "progress": 50, "filename": name,
        "report_meta": {"session": "test-session", "revision": 2, "field_revisions": {"gcode_state": 2}},
        "telemetry": {"reported": {"gcode_file": remote}},
    }
    monkeypatch.setattr(printer, "snapshot", lambda: state)
    sent = []

    def command(action, dispatch=None):
        dispatch(lambda: sent.append(action))
        state["state"] = "FAILED"
        state["report_meta"] = {"session": "test-session", "revision": 3, "field_revisions": {"gcode_state": 3}}
        return {"message": "Printer confirmed FAILED.", "confirmed": True}

    monkeypatch.setattr(printer, "command", command)
    stopped = client.post("/api/printer/command", headers=headers, json={"action": "stop", "confirm": "CANCEL PRINT"})
    assert stopped.status_code == 200, stopped.text
    saved = client.get("/api/cancel-recovery").json()["items"][0]
    assert saved["id"] == stopped.json()["cancel_recovery_id"]
    assert saved["layer"] == 2 and saved["available"]
    assert client.get(saved["source_url"]).content == original
    assert client.get(saved["photo_url"]).headers["content-type"] == "image/jpeg"
    payload = {"last_completed_layer": 1, "part_attached": True, "plate_unmoved": True, "z_reference_known": True}
    endpoint = f"/api/cancel-recovery/{saved['id']}/prepare"
    assert client.post(endpoint, headers=headers, json={**payload, "plate_unmoved": False}).status_code == 422
    prepared = client.post(endpoint, headers=headers, json=payload)
    assert prepared.status_code == 200, prepared.text
    review = prepared.json()
    assert review["start_layer"] == 2
    assert client.get(review["download_url"]).content.startswith(b"PK")
    assert sent == ["stop"]

    monitor.cancel_recovery.observe(serial, "test-session", {"gcode_state": "RUNNING"})
    assert client.get(review["download_url"]).status_code == 400

import io

from PIL import Image


def image_bytes():
    output = io.BytesIO()
    Image.new("RGB", (320, 240), "#303932").save(output, "PNG")
    return output.getvalue()


def test_dashboard_and_default_disarmed_state(client):
    assert client.get("/").status_code == 200
    state = client.get("/api/state").json()
    assert not state["monitor"]["armed"]
    assert not state["monitor"]["running"]
    assert not state["printer"]["connected"]


def test_mutations_require_local_request_header(client):
    assert client.post("/api/monitor/arm").status_code == 403


def test_cross_origin_requests_are_rejected(client, headers):
    assert client.post("/api/monitor/arm", headers={**headers, "Origin": "https://example.com"}).status_code == 403
    assert client.get("/api/state", headers={"Host": "attacker.example"}).status_code == 400


def test_arm_without_camera_or_printer_is_rejected(client, headers):
    assert client.post("/api/monitor/arm", headers=headers).status_code == 400
    assert not client.get("/api/state").json()["monitor"]["armed"]


def test_image_test_never_runs_printer_command(client, headers, monkeypatch):
    monitor = client.app.state.monitor
    def unexpected(*args, **kwargs):
        raise AssertionError("An image test must never run a printer command")
    monkeypatch.setattr(monitor.printer, "command", unexpected)
    monkeypatch.setattr(monitor.detector, "predict", lambda image, settings: (
        {"count": 1, "detections": [{"class": "spaghetti", "confidence": .99, "box": [0,0,100,100]}],
         "scores": {"spaghetti": .99}, "inference_ms": 1, "width": 320, "height": 240}, image_bytes()))
    response = client.post("/api/test-image", headers=headers, files={"file": ("print.png", image_bytes(), "image/png")}, data={"confidence": ".55"})
    assert response.status_code == 200
    assert response.json()["printer_actions"] is False
    assert response.json()["count"] == 1
    assert client.get(response.json()["image_url"]).status_code == 200
    assert not monitor.armed
    assert client.get("/api/events").json()[0]["kind"] == "test"


def test_invalid_image_returns_helpful_error(client, headers):
    result = client.post("/api/test-image", headers=headers, files={"file": ("bad.jpg", b"not an image", "image/jpeg")})
    assert result.status_code == 400
    assert "not a supported image" in result.json()["detail"]


def test_invalid_confidence_is_rejected(client, headers):
    result = client.post("/api/test-image", headers=headers, files={"file": ("print.png", image_bytes(), "image/png")}, data={"confidence": "1.5"})
    assert result.status_code == 400


def test_access_code_is_masked_and_preserved_on_settings_save(client, headers):
    values = client.get("/api/state").json()["settings"]
    values["printer"] = {"host": "192.168.1.8", "serial": "TESTSERIAL", "access_code": "TESTCODE", "verify_tls": False}
    response = client.put("/api/settings", headers=headers, json=values)
    assert response.status_code == 200
    assert response.json()["printer"]["access_code"] == ""
    assert response.json()["printer"]["has_access_code"]
    values["printer"]["access_code"] = ""
    assert client.put("/api/settings", headers=headers, json=values).status_code == 200
    assert client.app.state.monitor.settings.printer.access_code == "TESTCODE"
    assert "TESTCODE" not in client.get("/api/state").text


def test_camera_rejects_file_url(client, headers):
    values = client.get("/api/state").json()["settings"]
    values["camera"] = {"kind": "stream", "url": "file:///etc/passwd", "usb_index": 0}
    assert client.put("/api/settings", headers=headers, json=values).status_code == 400


def test_pause_threshold_cannot_be_lower_than_display_threshold(client, headers):
    values = client.get("/api/state").json()["settings"]
    values["detection"]["confidence"] = .9
    assert client.put("/api/settings", headers=headers, json=values).status_code == 400


def test_cancel_requires_explicit_confirmation(client, headers):
    response = client.post("/api/printer/command", headers=headers, json={"action": "stop"})
    assert response.status_code == 400
    assert "confirmation" in response.json()["detail"]


def test_browser_frames_rejected_outside_browser_monitoring(client, headers):
    response = client.post("/api/camera/frame", headers=headers, files={"file": ("frame.png", image_bytes(), "image/png")})
    assert response.status_code == 400


def test_snapshot_path_traversal_is_rejected(client):
    assert client.get("/api/images/settings.json").status_code == 404
    assert client.get("/api/images/not-a-snapshot.jpg").status_code == 404

import base64
import json
import ssl
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from app.cloud import BambuCloud, CloudCredentials
from app.config import PrinterConfig
from app.printer import BambuPrinter


ACCOUNT = "person@example.com"
PASSWORD = "private-test-password"
ACCESS_CODE = "TESTCODE"
DEVICE = {"dev_id": "P1STESTSERIAL", "name": "My P1S", "online": True, "dev_product_name": "P1S", "dev_access_code": ACCESS_CODE}


def token():
    claims = base64.urlsafe_b64encode(json.dumps({"username": "u_1234", "exp": time.time() + 3600}).encode()).decode().rstrip("=")
    return "header." + claims + ".test-signature"


def cloud_with(handler):
    return BambuCloud(httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False))


def device_response(request):
    assert request.url.path == "/v1/iot-service/api/user/bind"
    assert request.headers["Authorization"].startswith("Bearer ")
    return httpx.Response(200, json={"devices": [DEVICE], "code": None})


def test_password_login_discovers_printers_without_exposing_secrets():
    issued_token = token()
    def handler(request):
        assert request.url.host == "api.bambulab.com"
        if request.url.path.endswith("/login"):
            assert json.loads(request.content)["password"] == PASSWORD
            return httpx.Response(200, json={"accessToken": issued_token})
        return device_response(request)
    cloud = cloud_with(handler)
    status = cloud.login(ACCOUNT, PASSWORD, "global")
    assert status["authenticated"]
    assert status["printers"][0]["serial"] == DEVICE["dev_id"]
    assert status["session_only"]
    assert cloud.credentials().host == "us.mqtt.bambulab.com"
    assert cloud.credentials().username == "u_1234"
    serialized = json.dumps(status)
    assert all(secret not in serialized for secret in [PASSWORD, issued_token, ACCESS_CODE])
    assert not hasattr(cloud, "password")
    cloud.close()


def test_email_challenge_keeps_password_out_of_verification_request():
    requests = []
    def handler(request):
        requests.append(request)
        if request.url.path.endswith("sendemail/code"):
            assert json.loads(request.content) == {"email": ACCOUNT, "type": "codeLogin"}
            return httpx.Response(200, json={"code": 0})
        if request.url.path.endswith("/login"):
            payload = json.loads(request.content)
            if "password" in payload:
                return httpx.Response(200, json={"loginType": "verifyCode"})
            assert payload == {"account": ACCOUNT, "code": "123456"}
            return httpx.Response(200, json={"accessToken": token()})
        return device_response(request)
    cloud = cloud_with(handler)
    assert cloud.login(ACCOUNT, PASSWORD, "global")["challenge"] == "email"
    assert cloud.verify("123456")["authenticated"]
    assert sum(r.url.path.endswith("sendemail/code") for r in requests) == 1
    cloud.close()


def test_passwordless_email_code_and_resend_cooldown():
    sent = []
    cloud = cloud_with(lambda request: (sent.append(request) or httpx.Response(200, json={"code": 0})))
    assert cloud.login(ACCOUNT, "", "global", "email_code")["challenge"] == "email"
    with pytest.raises(ValueError, match="60 seconds"):
        cloud.resend_code()
    assert len(sent) == 1
    assert "password" not in json.loads(sent[0].content)
    cloud.close()


def test_totp_uses_csrf_cookie_and_server_side_challenge():
    key = "private-tfa-key"
    def handler(request):
        if request.url.path.endswith("/login"):
            return httpx.Response(200, json={"loginType": "tfa", "tfaKey": key})
        if request.url.path == "/api/csrf":
            assert request.url.host == "bambulab.com"
            return httpx.Response(204, headers={"set-cookie": "bbl_csrf_token=csrf-test; Path=/; Secure"})
        if request.url.path == "/api/sign-in/tfa":
            assert json.loads(request.content) == {"tfaKey": key, "tfaCode": "123456"}
            assert request.headers["x-bbl-csrf-token"] == "csrf-test"
            assert "bbl_csrf_token=csrf-test" in request.headers["cookie"]
            return httpx.Response(200, json={}, headers={"set-cookie": f"token={token()}; Path=/; Secure"})
        return device_response(request)
    cloud = cloud_with(handler)
    status = cloud.login(ACCOUNT, PASSWORD, "global")
    assert status["challenge"] == "totp"
    assert key not in json.dumps(status)
    assert cloud.verify("123456")["authenticated"]
    assert not cloud.tfa_key
    cloud.close()


def test_china_region_is_applied_to_api_and_broker():
    def handler(request):
        assert request.url.host == "api.bambulab.cn"
        if request.url.path.endswith("/login"):
            return httpx.Response(200, json={"accessToken": token()})
        return device_response(request)
    cloud = cloud_with(handler)
    cloud.login(ACCOUNT, PASSWORD, "china")
    assert cloud.credentials().host == "cn.mqtt.bambulab.com"
    cloud.close()


def test_wrong_code_can_be_retried_without_saving_or_echoing_it():
    def handler(request):
        if request.url.path.endswith("sendemail/code"):
            return httpx.Response(200, json={})
        if request.url.path.endswith("/login"):
            if json.loads(request.content)["code"] == "000000":
                return httpx.Response(400, json={"code": 2, "message": "private server detail"})
            return httpx.Response(200, json={"accessToken": token()})
        return device_response(request)
    cloud = cloud_with(handler)
    cloud.login(ACCOUNT, "", "global", "email_code")
    with pytest.raises(ValueError, match="did not accept"):
        cloud.verify("000000")
    assert cloud.status()["challenge"] == "email"
    assert cloud.verify("123456")["authenticated"]
    cloud.close()


def test_expired_challenge_does_not_send_a_code():
    cloud = cloud_with(lambda request: pytest.fail("Expired challenge sent a request"))
    cloud.challenge, cloud.challenge_until = "email", time.monotonic() - 1
    with pytest.raises(ValueError, match="expired"):
        cloud.verify("123456")
    cloud.close()


def test_redirect_cannot_forward_credentials_to_another_host():
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(307, headers={"Location": "https://example.com/collect"})
    cloud = cloud_with(handler)
    with pytest.raises(RuntimeError, match="HTTP 307"):
        cloud.login(ACCOUNT, PASSWORD, "global")
    assert len(calls) == 1
    cloud.close()


def test_http_errors_do_not_echo_provider_response_or_credentials():
    cloud = cloud_with(lambda request: httpx.Response(401, text=PASSWORD + ACCESS_CODE))
    with pytest.raises(ValueError) as error:
        cloud.login(ACCOUNT, PASSWORD, "global")
    assert PASSWORD not in str(error.value) and ACCESS_CODE not in str(error.value)
    assert not cloud.status()["authenticated"]
    cloud.close()


def test_logout_clears_tokens_devices_and_pending_challenges():
    cloud = cloud_with(lambda request: httpx.Response(200, json={"accessToken": token()}) if request.url.path.endswith("/login") else device_response(request))
    cloud.login(ACCOUNT, PASSWORD, "global")
    cloud.logout()
    assert not cloud.token and not cloud.username and not cloud.devices and not cloud.tfa_key
    assert not cloud.status()["authenticated"]
    with pytest.raises(ValueError, match="Sign in"):
        cloud.credentials()
    cloud.close()


def test_cloud_status_does_not_block_dashboard_during_network_requests():
    cloud = cloud_with(lambda request: httpx.Response(200, json={}))
    held, release = threading.Event(), threading.Event()
    def hold_lock():
        with cloud.lock:
            held.set()
            release.wait(2)
    worker = threading.Thread(target=hold_lock)
    worker.start()
    held.wait(1)
    try:
        assert cloud.status()["busy"] is True
    finally:
        release.set()
        worker.join()
        cloud.close()


def test_api_rejects_cloud_changes_while_monitoring(client, headers, monkeypatch):
    monitor = client.app.state.monitor
    monitor.running = True
    monkeypatch.setattr(monitor.cloud, "login", lambda *args: pytest.fail("Login should not run"))
    response = client.post("/api/cloud/login", headers=headers, json={"account":ACCOUNT,"password":PASSWORD})
    assert response.status_code == 400
    assert "Stop monitoring" in response.json()["detail"]
    monitor.running = False


def test_auth_validation_never_echoes_password_or_code(client, headers):
    response = client.post("/api/cloud/login", headers=headers, json={"account":"bad","password":PASSWORD,"region":"wrong"})
    assert response.status_code == 422
    assert PASSWORD not in response.text
    response = client.post("/api/cloud/verify", headers=headers, json={"code":"secret-not-numeric"})
    assert response.status_code == 422
    assert "secret-not-numeric" not in response.text


def test_cloud_device_import_and_state_never_expose_token_or_code(client, headers):
    monitor = client.app.state.monitor
    issued_token = token()
    monitor.cloud.token, monitor.cloud.username = issued_token, "u_1234"
    monitor.cloud.devices = [DEVICE]
    response = client.post("/api/cloud/printers/select", headers=headers, json={"serial":DEVICE["dev_id"]})
    assert response.status_code == 200
    assert monitor.settings.printer.connection_mode == "cloud"
    assert monitor.settings.printer.access_code == ACCESS_CODE
    assert monitor.settings.printer.host == ""
    state = client.get("/api/state").text
    assert issued_token not in state and ACCESS_CODE not in state
    assert not monitor.armed


def test_cloud_printer_must_belong_to_signed_in_account(client, headers):
    monitor = client.app.state.monitor
    monitor.cloud.token = token()
    response = client.post("/api/cloud/printers/select", headers=headers, json={"serial":"ANOTHERPRINTER"})
    assert response.status_code == 400
    assert "signed-in" in response.json()["detail"]


def test_cloud_mqtt_uses_verified_tls_and_cloud_credentials(monkeypatch):
    observed = {}
    printer = BambuPrinter()
    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass
        def username_pw_set(self, username, password):
            observed.update(username=username,password=password)
        def tls_set_context(self, context):
            assert context.check_hostname is True
            assert context.verify_mode == ssl.CERT_REQUIRED
        def reconnect_delay_set(self, *args):
            pass
        def connect(self, host, port, keepalive):
            observed.update(host=host,port=port)
        def loop_start(self):
            printer.connected = True
            printer.connected_event.set()
        def disconnect(self):
            pass
        def loop_stop(self):
            pass
    monkeypatch.setattr("app.printer.mqtt.Client", FakeClient)
    auth = CloudCredentials("us.mqtt.bambulab.com","u_1234","private-token",time.time()+3600)
    printer.connect(PrinterConfig(connection_mode="cloud",serial=DEVICE["dev_id"]),cloud=auth)
    assert observed == {"username":"u_1234","password":"private-token","host":"us.mqtt.bambulab.com","port":8883}
    assert printer.snapshot()["connection_mode"] == "cloud"
    printer.disconnect()


def test_expired_cloud_token_makes_printer_status_stale():
    printer = BambuPrinter()
    printer.config.connection_mode = "cloud"
    printer.connected = True
    printer.state_at = time.monotonic()
    printer.auth_expires_at = time.time() - 1
    assert not printer.snapshot()["fresh"]

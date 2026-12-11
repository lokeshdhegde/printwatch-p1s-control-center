"""Bambu authentication with remembered local credentials and provider sessions."""
from __future__ import annotations

import base64
import json
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field

import httpx


@dataclass(repr=False)
class CloudCredentials:
    host: str
    username: str
    token: str = field(repr=False)
    expires_at: float | None = None


class BambuCloud:
    def __init__(self, client=None, credential_store=None):
        self.lock = threading.RLock()
        self.client = client or httpx.Client(timeout=15, follow_redirects=False, trust_env=False,
            headers={"User-Agent": "bambu_network_agent/01.09.05.01", "Accept": "application/json",
                     "X-BBL-Client-Name": "Printwatch", "X-BBL-Client-Type": "slicer", "X-BBL-Language": "en-US"})
        self.attempts = deque()
        self.last_email_at = -float("inf")
        self.region = "global"
        self.account = ""
        self.token = ""
        self.username = ""
        self.expires_at = None
        self.devices = []
        self.challenge = None
        self.challenge_until = 0
        self.tfa_key = ""
        self.cached_status = {}
        self.credential_store = credential_store
        self.saved = credential_store.load() if credential_store else {}
        self.pending_password = ""
        self.storage_error = None
        self.preset_catalog = None
        self.preset_catalog_at = 0
        if self.saved.get("region") in {"global","china"}:
            self.region = self.saved["region"]
            self.account = self.saved.get("account","")
            expiry = self.saved.get("expires_at")
            if self.saved.get("auto_login") and self.saved.get("token") and (expiry is None or expiry>time.time()) and re.fullmatch(r"u_\d+",self.saved.get("username","")):
                self.token,self.username,self.expires_at = self.saved["token"],self.saved["username"],expiry
                self.devices = self._validated_devices({"devices":self.saved.get("devices",[])})
        self.status()

    @property
    def api_base(self):
        return "https://api.bambulab.cn" if self.region == "china" else "https://api.bambulab.com"

    @property
    def web_base(self):
        return "https://bambulab.cn" if self.region == "china" else "https://bambulab.com"

    def _throttle(self):
        now = time.monotonic()
        while self.attempts and now - self.attempts[0] > 60:
            self.attempts.popleft()
        if len(self.attempts) >= 12:
            raise ValueError("Too many sign-in attempts. Wait one minute and try again.")
        self.attempts.append(now)

    def _request(self, method, path, *, web=False, **kwargs):
        # Hosts are fixed, not derived from a form field or a redirect.
        try:
            response = self.client.request(method, (self.web_base if web else self.api_base) + path, **kwargs)
        except httpx.HTTPError:
            raise RuntimeError("Cannot reach Bambu Cloud. Check your internet connection and account region.") from None
        if response.status_code == 429:
            raise ValueError("Bambu Cloud is rate limiting sign-in. Wait before trying again.")
        if response.status_code in {401, 403}:
            if response.status_code == 401 and kwargs.get("headers", {}).get("Authorization"):
                self._reset()
                self._save({**self.saved,"token":"","username":"","expires_at":None,"devices":[]})
            if web and response.status_code == 403:
                raise ValueError("Bambu blocked authenticator-code sign-in. Try email-code sign-in, or check your account in Bambu Studio. No security challenge is bypassed.")
            raise ValueError("Bambu rejected the credentials or session. Check your account, password/code and region, then sign in again.")
        if response.status_code == 400:
            raise ValueError("Bambu did not accept the password or verification code. Check it, or request a new email code.")
        if not 200 <= response.status_code < 300:
            raise RuntimeError(f"Bambu Cloud request failed (HTTP {response.status_code}). Try again later.")
        if response.status_code == 204:
            return {}, response
        try:
            payload = response.json()
        except ValueError:
            raise RuntimeError("Bambu returned an unexpected sign-in page. Check your account in Bambu Studio and try again later.") from None
        if not isinstance(payload, dict):
            raise RuntimeError("Bambu returned an unsupported response.")
        if payload.get("error") or payload.get("code") not in (None, 0, "0", ""):
            raise ValueError("Bambu did not accept this request. Check your sign-in details or request a new code.")
        return payload, response

    def status(self):
        if not self.lock.acquire(blocking=False):
            return {**self.cached_status, "busy": True}
        try:
            authenticated = bool(self.token and (self.expires_at is None or time.time() < self.expires_at))
            challenge = self.challenge if time.monotonic() < self.challenge_until else None
            result = {"authenticated": authenticated, "account": self.account if authenticated or challenge else "",
                    "region": self.region, "expires_at": self.expires_at if authenticated else None,
                    "challenge": challenge, "session_only": self.credential_store is None, "busy": False,
                    "remembered_account":self.saved.get("account",""),"remembered_region":self.saved.get("region",self.region),
                    "has_saved_password":bool(self.saved.get("password")),
                    "storage_error":self.storage_error or (self.credential_store.warning if self.credential_store else None),
                    "credential_storage":self.credential_store.backend if self.credential_store else "memory",
                    "resend_after_seconds": round(max(0, 60 - (time.monotonic() - self.last_email_at))),
                    "printers": self._public_devices() if authenticated else []}
            self.cached_status = result
            return result
        finally:
            self.lock.release()

    def _public_devices(self):
        return [{"serial": d["dev_id"], "name": str(d.get("name") or d["dev_id"]),
                 "model": str(d.get("dev_product_name") or d.get("dev_model_name") or "Bambu printer"),
                 "online": bool(d.get("online")), "has_access_code": bool(d.get("dev_access_code"))} for d in self.devices]

    def _reset(self):
        self.token = self.username = self.account = self.tfa_key = ""
        self.expires_at = None
        self.devices = []
        self.challenge = None
        self.challenge_until = 0
        self.client.cookies.clear()
        self.status()

    def _save(self,values):
        if self.credential_store:
            try:
                self.credential_store.save(values)
                self.saved = values
                self.storage_error = None
            except OSError:
                self.storage_error = "Could not remember credentials. Check local storage; this session is still usable."

    def remembered_password(self,account,region):
        return self.saved.get("password","") if (account.strip(),region)==(self.saved.get("account"),self.saved.get("region")) else ""

    def restore_online(self):
        if not self.saved.get("auto_login"):
            return self.status()
        if self.status()["authenticated"]:
            try:return self.refresh_devices()
            except (ValueError,RuntimeError):
                if self.token:return self.status()  # A temporary outage does not erase a valid saved session.
        password = self.saved.get("password","")
        if password:
            return self.login(self.saved["account"],password,self.saved["region"])
        return self.status()

    def login(self, account: str, password: str, region: str, method: str = "password"):
        with self.lock:
            self._throttle()
            previous_account = (self.account, self.region)
            self._reset()
            self.account, self.region = account.strip(), region
            self.pending_password = password if method=="password" else ""
            if previous_account != (self.account, self.region):
                self.last_email_at = -float("inf")
            if method == "email_code":
                self.challenge, self.challenge_until = "email", time.monotonic() + 600
                self.resend_code()
                return self.status()
            try:
                payload, _ = self._request("POST", "/v1/user-service/user/login", json={"account": self.account, "password": password, "apiError": ""})
            except Exception:
                self.pending_password = ""
                raise
            # Only successful authentication commits the remembered password.
            if payload.get("accessToken"):
                self._finish_login(payload)
            elif payload.get("loginType") == "verifyCode":
                self.challenge, self.challenge_until = "email", time.monotonic() + 600
                self.resend_code()
            elif payload.get("loginType") == "tfa" and payload.get("tfaKey"):
                self.challenge, self.challenge_until = "totp", time.monotonic() + 600
                self.tfa_key = payload["tfaKey"]
            else:
                raise ValueError("Bambu did not complete sign-in. Try email-code sign-in or check your account in Bambu Studio.")
            return self.status()

    def resend_code(self):
        with self.lock:
            if not self.challenge or time.monotonic() >= self.challenge_until:
                raise ValueError("The sign-in challenge expired. Start sign-in again.")
            if self.challenge != "email":
                raise ValueError("Use the current code from your authenticator app, or start email-code sign-in.")
            if time.monotonic() - self.last_email_at < 60:
                raise ValueError("Wait 60 seconds before requesting another email code.")
            # Set the cooldown before sending so network failures cannot cause a resend loop.
            self.last_email_at = time.monotonic()
            self._request("POST", "/v1/user-service/user/sendemail/code", json={"email": self.account, "type": "codeLogin"})
            return self.status()

    def verify(self, code: str):
        with self.lock:
            self._throttle()
            if not self.challenge or time.monotonic() >= self.challenge_until:
                raise ValueError("The sign-in challenge expired. Start sign-in again.")
            if self.challenge == "email":
                payload, _ = self._request("POST", "/v1/user-service/user/login", json={"account": self.account, "code": code})
            else:
                _, csrf_response = self._request("GET", "/api/csrf", web=True)
                csrf = csrf_response.cookies.get("bbl_csrf_token")
                if not csrf:
                    raise ValueError("Bambu could not start authenticator verification. Try email-code sign-in.")
                payload, response = self._request("POST", "/api/sign-in/tfa", web=True,
                    headers={"x-bbl-csrf-token": csrf}, json={"tfaKey": self.tfa_key, "tfaCode": code})
                if not payload.get("accessToken"):
                    payload["accessToken"] = response.cookies.get("token")
            if not payload.get("accessToken"):
                raise ValueError("Bambu did not finish verification. Check your code or start sign-in again.")
            self._finish_login(payload)
            return self.status()

    def _finish_login(self, payload):
        token = payload.get("accessToken")
        if not isinstance(token, str) or not token or len(token) > 16384 or any(c in token for c in "\r\n"):
            raise RuntimeError("Bambu returned an invalid account token.")
        claims = {}
        try:
            encoded = token.split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        except (IndexError, ValueError, UnicodeDecodeError):
            pass
        # Claims only supply broker metadata, never permission to access this app.
        # The candidate token must first work against Bambu's authenticated device API.
        headers = {"Authorization": "Bearer " + token}
        bound, _ = self._request("GET", "/v1/iot-service/api/user/bind", headers=headers)
        username = claims.get("username", "") if isinstance(claims, dict) else ""
        if not re.fullmatch(r"u_\d+", str(username)):
            preference, _ = self._request("GET", "/v1/design-user-service/my/preference", headers=headers)
            username = "u_" + str(preference.get("uid", ""))
        if not re.fullmatch(r"u_\d+", username):
            raise RuntimeError("Bambu did not return a usable account ID for printer connection.")
        devices = self._validated_devices(bound)
        expiry = None
        if isinstance(claims, dict) and isinstance(claims.get("exp"), (int, float)):
            expiry = float(claims["exp"])
        elif isinstance(payload.get("expiresIn"), (int, float)):
            expiry = time.time() + max(0, min(float(payload["expiresIn"]), 365 * 86400))
        if expiry is not None and expiry <= time.time():
            raise ValueError("Bambu returned an expired session. Sign in again.")
        self.token, self.username, self.expires_at, self.devices = token, username, expiry, devices
        self._save({"account":self.account,"region":self.region,"token":token,"username":username,
                    "expires_at":expiry,"devices":devices,"auto_login":True,
                    "password":self.pending_password or self.remembered_password(self.account,self.region)})
        self.pending_password = ""
        self.challenge, self.tfa_key, self.challenge_until = None, "", 0
        self.client.cookies.clear()

    @staticmethod
    def _validated_devices(payload):
        devices = payload.get("devices")
        if not isinstance(devices, list):
            raise RuntimeError("Bambu did not return a printer list.")
        return [dict(d) for d in devices if isinstance(d, dict) and isinstance(d.get("dev_id"), str)
                and re.fullmatch(r"[A-Za-z0-9]{1,40}", d["dev_id"])]

    def credentials(self):
        with self.lock:
            if not self.status()["authenticated"]:
                raise ValueError("Sign in to Bambu Cloud first. Your previous session may have expired.")
            return CloudCredentials("cn.mqtt.bambulab.com" if self.region == "china" else "us.mqtt.bambulab.com",
                                    self.username, self.token, self.expires_at)

    def refresh_devices(self):
        with self.lock:
            auth = self.credentials()
            payload, _ = self._request("GET", "/v1/iot-service/api/user/bind", headers={"Authorization": "Bearer " + auth.token})
            self.devices = self._validated_devices(payload)
            self._save({**self.saved,"devices":self.devices})
            return self.status()

    def slicer_presets(self, refresh=False):
        """Read the signed-in account's presets; never write to Cloud."""
        with self.lock:
            auth = self.credentials()
            owner = (self.region, self.account, self.username)
            if not refresh and self.preset_catalog and self.preset_catalog['owner'] == owner and time.monotonic()-self.preset_catalog_at < 300:
                return self.preset_catalog['presets']
            payload, _ = self._request('GET', '/v1/iot-service/api/slicer/setting',
                params={'version':'1.0.0.0'}, headers={'Authorization':'Bearer '+auth.token})
            presets = []
            for remote, category in [('printer','printer'),('print','process'),('filament','filament')]:
                group = payload.get(remote, {})
                if not isinstance(group, dict):continue
                for scope in ('private','public'):
                    entries = group.get(scope, [])
                    if not isinstance(entries, list):continue
                    for item in entries[:2000]:
                        if not isinstance(item, dict):continue
                        identity, name = item.get('setting_id'), item.get('name')
                        if not isinstance(identity, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',identity) or not isinstance(name,str):continue
                        presets.append({'setting_id':identity,'name':name[:240], 'category':category,
                            'scope':'user' if scope=='private' else 'system','version':str(item.get('version') or '')[:40],
                            'updated_at':str(item.get('update_time') or '')[:60]})
            self.preset_catalog = {'owner':owner,'presets':presets}
            self.preset_catalog_at = time.monotonic()
            return presets

    def slicer_preset(self, identity):
        with self.lock:
            if not isinstance(identity,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',identity):raise ValueError('Choose a preset from your Cloud list.')
            entry = next((p for p in self.slicer_presets() if p['setting_id']==identity),None)
            if not entry:raise ValueError('This preset is no longer in your Cloud account. Refresh the list.')
            auth = self.credentials()
            payload, _ = self._request('GET', '/v1/iot-service/api/slicer/setting/'+identity,
                params={'version':'1.0.0.0'},headers={'Authorization':'Bearer '+auth.token})
            if not isinstance(payload.get('setting'),dict) or len(json.dumps(payload))>1024*1024:raise ValueError('Bambu returned an incomplete or oversized preset.')
            expected = {'printer':'printer','print':'process','filament':'filament'}.get(payload.get('type'))
            if expected != entry['category']:raise ValueError('The Cloud preset type changed. Refresh the list.')
            return entry, payload

    def device(self, serial):
        with self.lock:
            self.credentials()
            for device in self.devices:
                if device["dev_id"] == serial:
                    return dict(device)
            raise ValueError("Select a printer from your signed-in Bambu account.")

    def logout(self,forget=False):
        with self.lock:
            self._reset()
            self.pending_password = ""
            if forget:
                if self.credential_store:self.credential_store.clear()
                self.saved = {}
            else:
                self._save({**self.saved,"token":"","username":"","expires_at":None,"devices":[],"auto_login":False})
            return self.status()

    def close(self):
        self._reset()
        self.pending_password = ""
        self.client.close()

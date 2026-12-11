from __future__ import annotations

import json
import socket
import ssl
import threading
import time
import uuid

import paho.mqtt.client as mqtt

from app.config import PrinterConfig
from app.cloud import CloudCredentials
from app.control import control_status, firmware_version
from app.telemetry import build_telemetry, merge_report
from app.recovery_protocol import POWER_LOSS_PROMPT, power_loss_resume_body


LAN_STATUS_TIMEOUT = 60


def tls_context(verify: bool):
    context = ssl.create_default_context() if verify else ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if not verify:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    context.maximum_version = ssl.TLSVersion.TLSv1_2
    return context


class BambuPrinter:
    def __init__(self):
        self.client = None
        self.config = PrinterConfig()
        self.condition = threading.Condition(threading.RLock())
        self.command_lock = threading.Lock()
        self.connected_event = threading.Event()
        self.connected = False
        self.connected_at = 0.0
        self.error = None
        self.connection_error_kind = None
        self.mqtt_reason = None
        self.report = {}
        self.state_at = 0.0
        self.layer_at = 0.0
        self.state_revision = 0
        self.auth_expires_at = None
        self.full_state_at = 0.0
        self.refresh_stop = threading.Event()
        self.refresh_thread = None
        self.firmware = None
        self.last_command_error = None
        self.pending_command = None
        self.info = {}
        self.report_revision = 0
        self.telemetry_revision = -1
        self.telemetry_cache = None
        self.error_catalog = None
        self.on_report = None
        self.on_job_report = None
        # Merged MQTT deltas are useful for display, but cached progress must
        # never authorize recovery. Track explicit fields in each connection.
        self.report_session = uuid.uuid4().hex
        self.report_fields = {}
        self.progress_revision = 0
        self.report_field_revisions = {}
        self._command_endpoint = None

    def disconnect(self):
        self.refresh_stop.set()
        if self.refresh_thread and self.refresh_thread is not threading.current_thread():
            self.refresh_thread.join(timeout=2)
        self.refresh_thread = None
        client, self.client = self.client, None
        if client:
            client.disconnect()
            client.loop_stop()
        with self.condition:
            self.connected = False
            self.connected_at = 0.0
            self.state_at = 0
            self.full_state_at = 0
            self.layer_at = 0
            self.report = {}
            self.report_fields = {}
            self.report_field_revisions = {}
            self._command_endpoint = None
            self.firmware = None
            self.last_command_error = None
            self.pending_command = None
            self.info = {}
            self.report_revision += 1
            self.connected_event.clear()
            self.condition.notify_all()

    def connect(self, config: PrinterConfig, *, cloud: CloudCredentials | None = None):
        self.disconnect()
        if config.connection_mode == "cloud" and (not cloud or not config.serial):
            raise ValueError("Sign in to Bambu Cloud and select your printer first.")
        if config.connection_mode == "lan" and not all([config.host, config.serial, config.access_code]):
            raise ValueError("Enter the printer IP, serial number, and LAN access code in Settings.")
        if config.connection_mode == 'lan' and len(config.access_code.strip())!=8:
            self.error = f'The saved LAN access code has {len(config.access_code.strip())} characters. P1S/P1P LAN codes have 8 characters. Replace it in Settings with the current code on the printer’s WLAN / LAN Only screen. Use the LAN access code, not a Cloud verification code.'
            self.connection_error_kind = 'credentials'
            raise ValueError(self.error)
        self.config = config.model_copy(deep=True)
        self.error = None
        self.connection_error_kind = None
        self.mqtt_reason = None
        use_cloud = config.connection_mode == "cloud"
        # Rebuild LAN sessions on disconnect. Reusing a Paho client would
        # republish unfinished QoS 1 packets after the connection comes back.
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="printwatch-" + uuid.uuid4().hex[:12],
                             protocol=mqtt.MQTTv311, clean_session=True, reconnect_on_failure=use_cloud)
        client.username_pw_set(cloud.username if use_cloud else "bblp", cloud.token if use_cloud else config.access_code)
        client.tls_set_context(ssl.create_default_context() if use_cloud else tls_context(config.verify_tls))
        self.auth_expires_at = cloud.expires_at if use_cloud else None
        client.reconnect_delay_set(2, 30)
        client.connect_timeout = 6
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_connect_fail = self._on_connect_fail
        client.on_message = self._on_message
        self.client = client
        # Make the initial TCP/TLS handshake here: connect_async hides certificate,
        # DNS and socket exceptions behind an unhelpful ten-second timeout.
        try:
            client.connect(cloud.host if use_cloud else config.host, 8883, keepalive=30)
        except ssl.SSLCertVerificationError:
            self.connection_error_kind = 'certificate'
            self.error = ('Bambu Cloud TLS certificate verification failed. Check the Mac clock and trusted certificates.' if use_cloud else
                          'Printer TLS certificate verification failed. Bambu printers use a local self-signed certificate. Turn off “Verify printer TLS certificate” in Settings unless you installed a trusted printer CA. The LAN connection still uses TLS encryption.')
        except socket.gaierror:
            self.connection_error_kind = 'address';self.error = 'Cannot resolve the MQTT host. Check the printer IP / hostname or your internet connection.'
        except (TimeoutError,ConnectionRefusedError):
            self.connection_error_kind = 'network';self.error = ('Bambu Cloud MQTT port 8883 is not reachable. Check your network.' if use_cloud else
                'Printer MQTT port 8883 is not reachable. Check the current printer IP, same-LAN access, guest Wi-Fi isolation and macOS Local Network permission.')
        except ssl.SSLError:
            self.connection_error_kind = 'tls';self.error = 'The MQTT TLS handshake failed. Check the printer address, network and TLS settings.'
        except OSError:
            self.connection_error_kind = 'network';self.error = 'Cannot open the MQTT network connection. Check the printer IP, network route and macOS Local Network permission.'
        if self.error:
            error=self.error;self.disconnect();raise RuntimeError(error)
        client.loop_start()
        if not self.connected_event.wait(10) or not self.connected:
            self.disconnect()
            raise RuntimeError(self.error or ("Cannot connect to Bambu Cloud MQTT. Check your internet connection, sign-in region and printer cloud connectivity."
                                             if use_cloud else "The printer did not answer the MQTT login. Check its IP, current LAN code and whether other local clients have filled its MQTT connection slots."))
        self.refresh_stop = threading.Event()
        self.refresh_thread = threading.Thread(target=self._refresh_status, name="printwatch-status-refresh", daemon=True)
        self.refresh_thread.start()
        self._command_endpoint={'host':cloud.host if use_cloud else config.host,'username':cloud.username if use_cloud else 'bblp',
                                'password':cloud.token if use_cloud else config.access_code,
                                'tls_context':ssl.create_default_context() if use_cloud else tls_context(config.verify_tls)}
        return self.snapshot()

    def request_status(self):
        client = self.client
        if client and self.connected:
            # Read-only telemetry requests; never print-control commands.
            client.publish(f"device/{self.config.serial}/request", json.dumps({"pushing":{"sequence_id":"0","command":"pushall"}}))

    def _refresh_status(self):
        interval = 10 if self.config.connection_mode == "lan" else 20
        while not self.refresh_stop.wait(interval):
            try:self.request_status()
            except (OSError,RuntimeError):pass

    def lan_reconnect_needed(self):
        with self.condition:
            if self.config.connection_mode != "lan" or self.client is None:
                return False
            last_status = self.state_at or self.connected_at
            return not self.connected or bool(last_status and time.monotonic() - last_status >= LAN_STATUS_TIMEOUT)

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if client is not self.client:
            return
        with self.condition:
            self.connected = not reason_code.is_failure
            self.mqtt_reason = str(reason_code)
            self.connection_error_kind = None if self.connected else 'credentials' if getattr(reason_code,'value',None) in {134,135} else 'mqtt'
            if self.connected:
                self.error=None
                self.connected_at = time.monotonic()
                self.report_session=uuid.uuid4().hex
                # Paho reconnects this client without calling disconnect().
                # A new connection must not inherit the previous job/HMS or
                # allow a partial boot report to make that cache look current.
                self.report={}
                self.report_revision+=1
                self.report_fields={}
                self.report_field_revisions={}
                self.state_at=self.full_state_at=self.layer_at=0
            elif self.config.connection_mode=='lan':
                self.error=f'Printer rejected MQTT login ({reason_code}). Check the current 8-character LAN access code on the printer. Username is bblp automatically. LAN mode can change the code; save the current code in Settings. Developer Mode controls commands after login and does not fix an incorrect password.'
            else:self.error=f'Bambu Cloud rejected MQTT login ({reason_code}). Sign in again and check your account region.'
            self.connected_event.set()
        if self.connected:
            client.subscribe(f"device/{self.config.serial}/report", qos=0)
            self.request_status()
            client.publish(f"device/{self.config.serial}/request", json.dumps({"info":{"sequence_id":"0","command":"get_version"}}))

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        if client is not self.client:
            return
        with self.condition:
            self.connected = False
            self.connected_at = 0.0
            self.state_at = 0
            self.full_state_at = 0
            self.layer_at = 0
            # A disconnect immediately following CONNACK must not erase the
            # authentication rejection with a generic reconnect message.
            if self.connection_error_kind not in {'credentials','mqtt','certificate'}:
                self.error = "Printer disconnected. Waiting for " + ("cloud" if self.config.connection_mode == "cloud" else "LAN") + " connection."
            self.condition.notify_all()

    def _on_connect_fail(self, client, userdata):
        if client is not self.client:return
        with self.condition:
            if self.connection_error_kind not in {'credentials','mqtt','certificate'}:
                self.connection_error_kind='network'
                self.error='MQTT reconnection failed. Check the saved IP, network access and TLS settings. Retrying automatically.'
            self.condition.notify_all()

    def _on_message(self, client, userdata, message):
        if client is not self.client:
            return
        # A broker's retained status is historical, not evidence from this
        # connection. Wait for the live push_status/pushall response instead.
        if getattr(message,'retain',False):return
        try:
            payload = json.loads(message.payload)
            if not isinstance(payload, dict):return
            report = payload.get("print", {})
            if not isinstance(report,dict):return
            with self.condition:
                self.firmware = firmware_version(payload.get("info")) or self.firmware
                if isinstance(payload.get("info"),dict):
                    merge_report(self.info,payload["info"],delta=False)
                pending = self.pending_command
                acknowledgement=payload.get(pending.get('section','print'),{}) if pending else {}
                if (pending and isinstance(acknowledgement, dict)
                        and acknowledgement.get("command", pending['action']) == pending["action"]
                        and str(acknowledgement.get("sequence_id")) == pending["sequence"]):
                    outcome = str(acknowledgement.get("result", "")).lower()
                    if outcome in {"fail", "failed", "error", "reject", "rejected"}:
                        pending["rejected"] = True
                    elif outcome in {"ok", "success"}:
                        pending["accepted"] = True
                if report.get("gcode_state") == "RUNNING" and self.report.get("gcode_state") not in {"RUNNING", "PAUSE"}:
                    self.layer_at = 0
                if (report.get("gcode_state") in {"PREPARE", "SLICING", "RUNNING"}
                        and self.report.get("gcode_state") not in {"PREPARE", "SLICING", "RUNNING", "PAUSE"}):
                    self.report.pop("s_obj", None)
                    self.report.pop("plate_idx", None)
                if "layer_num" in report:
                    self.layer_at = time.monotonic()
                merge_report(self.report,report,delta=report.get("msg") != 0)
                self.report_revision += 1
                now=time.monotonic()
                for key in report:
                    self.report_fields[key]=now
                    self.report_field_revisions[key]=self.report_revision
                if any(key in report for key in ('mc_percent','layer_num','total_layer_num')):
                    self.progress_revision+=1
                if "gcode_state" in report:
                    self.state_at = time.monotonic()
                    self.full_state_at = self.state_at
                    self.state_revision += 1
                elif report.get("command") == "push_status" and self.report.get("gcode_state") in {"RUNNING","PAUSE","IDLE","FINISH","FAILED","PREPARE","SLICING"}:
                    # P1S status messages are deltas: unchanged gcode_state is omitted.
                    # A recent explicit state remains valid while ordered status pushes arrive.
                    if self.full_state_at and time.monotonic()-self.full_state_at < 120:
                        self.state_at = time.monotonic()
                self.condition.notify_all()
                job_report = (self.config.serial, self.report_session, report) if (
                    self.on_job_report and self.connected and report.get('command') in {None, 'push_status'}
                    and not getattr(message, 'retain', False)
                    and (self.auth_expires_at is None or time.time() < self.auth_expires_at)
                ) else None
            if job_report:
                self.on_job_report(*job_report)
            if self.on_report and ('hms' in report or 'print_error' in report):
                try:self.on_report()
                except Exception:pass  # The independent collector retries without interrupting MQTT.
        except (ValueError, TypeError):
            return

    def snapshot(self):
        with self.condition:
            report = dict(self.report)
            age = time.monotonic() - self.state_at if self.state_at else None
            connected = self.connected
            layer_age = time.monotonic() - self.layer_at if self.layer_at else None
            expired = self.auth_expires_at is not None and time.time() >= self.auth_expires_at
            baseline_age = time.monotonic()-self.full_state_at if self.full_state_at else age
            controls = control_status(report, self.firmware, self.config.connection_mode, self.last_command_error)
            if self.telemetry_revision != self.report_revision:
                self.telemetry_cache = build_telemetry(self.report,self.info)
                self.telemetry_revision = self.report_revision
            telemetry = self.telemetry_cache
            if self.error_catalog:
                issues=self.error_catalog.decode(telemetry['health'])
                telemetry={**telemetry,'health':{**telemetry['health'],'issues':issues,'issue_count':sum(i['severity']!='info' for i in issues)}}
            report_meta={'session':self.report_session,'revision':self.report_revision,'progress_revision':self.progress_revision,
                         'field_ages':{key:round(time.monotonic()-seen,2) for key,seen in self.report_fields.items()
                                       if key in {'gcode_state','mc_percent','layer_num','total_layer_num','subtask_name','gcode_file','task_id','subtask_id','job_id','hms','print_error','stg_cur','mc_print_line_number','gcode_file_prepare_percent','lights_report','nozzle_temper','nozzle_target_temper','bed_temper','bed_target_temper'}}}
            report_meta['field_revisions']={key:self.report_field_revisions[key] for key in report_meta['field_ages'] if key in self.report_field_revisions}
        return {
            "connection_mode": self.config.connection_mode,
            "connected": connected,
            "connection_error_kind": self.connection_error_kind,
            "mqtt_reason": self.mqtt_reason,
            "fresh": bool(connected and not expired and age is not None and age < 30 and baseline_age is not None and baseline_age < 120),
            "status_age_seconds": round(age, 1) if age is not None else None,
            "state": report.get("gcode_state", "UNKNOWN"),
            "progress": report.get("mc_percent"),
            "remaining_minutes": report.get("mc_remaining_time"),
            "filename": report.get("subtask_name") or report.get("gcode_file") or "No active print",
            "nozzle_temp": report.get("nozzle_temper"),
            "nozzle_target": report.get("nozzle_target_temper"),
            "bed_temp": report.get("bed_temper"),
            "bed_target": report.get("bed_target_temper"),
            "layer": report.get("layer_num"),
            "layer_fresh": bool(connected and not expired and layer_age is not None and layer_age < 120),
            "total_layers": report.get("total_layer_num"),
            "control": controls,
            "report_meta": report_meta,
            "telemetry": telemetry,
            "error": "Bambu Cloud session expired. Sign in again." if expired else self.error,
        }

    def command(self, action: str, dispatch=None, *, isolated=False):
        if action not in {"pause", "resume", "stop", "light_on", "light_off"}:
            raise ValueError("Unsupported printer command.")
        with self.command_lock:
            snapshot = self.snapshot()
            if not snapshot["fresh"]:
                raise RuntimeError("Printer status is unavailable or stale. Connect and wait for fresh status before controlling it.")
            if action in {"pause", "resume", "stop"} and snapshot["control"]["blocked"]:
                raise RuntimeError(snapshot["control"]["reason"])
            allowed = {"pause": {"RUNNING"}, "resume": {"PAUSE"}, "stop": {"RUNNING", "PAUSE", "PREPARE", "SLICING"}}
            if action in allowed and snapshot["state"] not in allowed[action]:
                raise ValueError(f"Cannot {action} while printer is {snapshot['state']}.")
            sequence = str(time.time_ns() // 1_000_000)
            if action.startswith("light_"):
                command = {"system": {"sequence_id": sequence, "command": "ledctrl", "led_node": "chamber_light", "led_mode": action[6:],
                                      "led_on_time": 500, "led_off_time": 500, "loop_times": 0, "interval_time": 0}}
            else:
                recovery=action=='resume' and snapshot.get('telemetry',{}).get('health',{}).get('print_error')==POWER_LOSS_PROMPT
                body=power_loss_resume_body(snapshot) if recovery else {'command':action,'param':''}
                command = {"print": {**body,"sequence_id":sequence}}
            client = self.client
            if client is None:
                raise RuntimeError("Printer disconnected before the command could be sent.")
            delivery=None
            if isolated:
                if action!='resume' or not recovery:raise ValueError('Isolated recovery delivery only supports the standard power-loss Resume.')
                if not self._command_endpoint:raise RuntimeError('Recovery delivery is unavailable. Reconnect the saved printer first.')
                from app.recovery_transport import OneAttemptPublisher
                delivery=OneAttemptPublisher(self._command_endpoint);client=delivery
            with self.condition:
                revision = self.state_revision
                pending = {"sequence": sequence, "action": action, "rejected": False}
                self.pending_command = pending
            def send():
                current=self.snapshot()
                if (not current['fresh'] or current['report_meta']['session']!=snapshot['report_meta']['session']):
                    raise RuntimeError('Command withdrawn because the printer connection or fresh status changed before dispatch.')
                if action in {"pause", "resume", "stop"}:
                    controls = current["control"]
                    if controls["blocked"]:raise RuntimeError(controls["reason"])
                    if current['state'] not in allowed[action]:
                        raise RuntimeError('Command withdrawn because the printer state changed before dispatch.')
                    if action=='resume':
                        current_recovery=current.get('telemetry',{}).get('health',{}).get('print_error')==POWER_LOSS_PROMPT
                        if current_recovery!=recovery or (recovery and power_loss_resume_body(current)!=body):
                            raise RuntimeError('Resume withdrawn because the power-loss prompt or job ID changed before dispatch.')
                return client.publish(f"device/{self.config.serial}/request", json.dumps(command), qos=1)
            try:
                if delivery:delivery.open()
                result = dispatch(send) if dispatch else send()
                result.wait_for_publish(timeout=5)
                if result.rc != mqtt.MQTT_ERR_SUCCESS:
                    raise RuntimeError("MQTT publication was not confirmed. The printer command is uncertain and was not retried; check the printer state before any further action.")
                mqtt_confirmed=result.is_published()
                if action.startswith("light_"):
                    if not mqtt_confirmed:raise RuntimeError('MQTT did not acknowledge the light request. It may have reached the printer; delivery is unconfirmed.')
                    return {"delivered": True, "confirmed": False, "message": "Light command delivered; visual verification is required."}
                expected = {"pause": {"PAUSE"}, "resume": {"RUNNING"}, "stop": {"IDLE", "FAILED", "FINISH"}}[action]
                deadline = time.monotonic() + 15
                with self.condition:
                    while time.monotonic() < deadline:
                        if self.report_session!=snapshot['report_meta']['session']:
                            break
                        if pending["rejected"]:
                            raise RuntimeError("The printer rejected this command. MQTT delivery is not permission to control it. Check printer authorization; use Bambu Handy/Studio for the current print.")
                        if self.state_revision > revision and self.report.get("gcode_state") in expected:
                            self.last_command_error = None
                            return {"delivered": mqtt_confirmed, "confirmed": True, "message": f"Printer confirmed {self.report['gcode_state']}."+
                                    ('' if mqtt_confirmed else ' MQTT acknowledgement was not observed. The request was not repeated.')}
                        if not self.connected:
                            break
                        self.condition.wait(timeout=min(0.5, max(0, deadline - time.monotonic())))
                raise RuntimeError((f'MQTT accepted the {action} request, but the printer did not confirm the requested state.' if mqtt_confirmed else
                                    f'MQTT acknowledgement is missing and the printer did not confirm the {action} state. The printer may have received the request.')+
                                   ' The command is unconfirmed; it was not retried. Inspect the printer before acting again. Check its current error and control authorization if it remains paused.')
            except RuntimeError as error:
                self.last_command_error = str(error)
                raise
            finally:
                self.pending_command = None
                if delivery:delivery.close()

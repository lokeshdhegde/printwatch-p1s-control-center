from __future__ import annotations

import threading
import time
import uuid
import hashlib
import json
import os

from app.camera import Camera
from app.cloud import BambuCloud
from app.config import load_settings, public_settings, save_settings, Settings
from app.credentials import CredentialStore
from app.discovery import discover_printer
from app.detector import Detector
from app.policy import PausePolicy, live_stage
from app.printer import BambuPrinter
from app.store import Store
from app.videos import VideoJobs
from app.review import TemporalReview, annotate_review
from app.learning import LearningStore
from app.training import TrainingJobs
from app.print_files import PrintFiles
from app.print_history import PrintHistory
from app.cancel_recovery import CancelRecovery
from app.current_preview import CurrentPreview
from app.gemini import GeminiChat, redact
from app.diagnostics import ErrorCenter
from app.bed_guard import BedGuard
from app.power_recovery import PowerRecovery
from app.automatic_light import AutomaticLight
from app.presets import PresetStore
from app.slicing import SlicerJobs
from app.action_history import context as history_context, result as history_result, detection_evidence, bed_evidence


class Monitor:
    def __init__(self):
        self.settings = load_settings()
        self.store = Store()
        self.detector = Detector()
        self.examples = LearningStore()
        self.training = TrainingJobs(self.examples,self.detector)
        self.training.restore(self.settings.learning.profile,self.camera_fingerprint())
        self.videos = VideoJobs(self.detector, self.store, capture=self.collect_example)
        self.learning_session = uuid.uuid4().hex
        self.printer = BambuPrinter()
        from app import config
        self.print_files = PrintFiles(config.DATA/'print-files')
        self.print_history = PrintHistory(config.DATA/'print-history.sqlite3')
        self.cancel_recovery = CancelRecovery(config.DATA/'cancel-recovery')
        self.current_preview = CurrentPreview(config.DATA/'print-previews')
        self.gemini = GeminiChat(config.DATA/'gemini')
        self.errors = ErrorCenter(config.DATA/'errors')
        self.bed_guard = BedGuard(config.DATA/'bed-guard')
        self.bed_guard.context(self.settings.printer.serial,self.camera_fingerprint(),self.settings.bed_guard)
        self.power_recovery=PowerRecovery(config.DATA/'power-recovery')
        self.power_recovery.context(self.settings.printer.serial,self.settings.power_recovery)
        self.automatic_light=AutomaticLight()
        self.automatic_light.context(self.settings.printer.serial,self.settings.lighting)
        self.printer.error_catalog = self.errors.catalog
        self.printer.on_report = self.collect_printer_errors
        self.printer.on_job_report = self.collect_print_history
        self.presets = PresetStore(config.DATA/'presets')
        self.slicing = SlicerJobs(config.DATA/'studio-jobs',self.print_files,self.presets)
        self.cloud = BambuCloud(credential_store=CredentialStore(config.DATA))
        self.camera = Camera()
        self.policy = PausePolicy()
        self.review = TemporalReview()
        self.lock = threading.RLock()
        self.lifecycle_lock = threading.Lock()
        self.stop_event = threading.Event()
        self.thread = None
        self.running = False
        self.armed = False
        self.result = None
        self.annotated = None
        self.result_at = 0
        self.frame_count = 0
        self.started_at = None
        self.error = None
        self.policy_state = {}
        self.action_in_progress = False
        self.action_generation = 0
        self.cloud_restore_started = False
        self.cloud_restore_thread = None
        self.connection_stop = threading.Event()
        self.auto_monitor_pending = self.settings.camera.auto_start and os.environ.get('PRINTWATCH_AUTOSTART_CAMERA','1')!='0'
        self.next_connect_at = 0
        self.next_cloud_restore_at = 0
        self.auto_arm_job = None
        self.auto_arm_job_finished = False
        self.recovery_history_phase = None
        self.history_warning = None
        self.print_history_warning = None
        self.store.sanitize = lambda value:redact(value,self,self.gemini.saved.get('api_key',''))
        self.store.on_event = self.record_error_event
        self.camera.on_reconnect = self.record_camera_reconnect
        for event in self.store.list():self.record_error_event(event)

    def launch(self):
        self.slicing.launch()
        self.bed_guard.launch(self.check_print_guards)
        self.errors.launch(self.collect_errors)
        threading.Thread(target=self.detector.warm, args=(self.settings.detection,), name="printwatch-model", daemon=True).start()
        if not self.cloud_restore_started:
            self.cloud_restore_started = True
            self.cloud_restore_thread = threading.Thread(target=self.keep_connections, name="printwatch-connections", daemon=True)
            self.cloud_restore_thread.start()

    def collect_printer_errors(self):
        self.errors.observe_printer(self.printer.snapshot(),self.settings.printer.serial)

    def collect_print_history(self, serial, session, report):
        try:
            self.print_history.observe(serial, session, report)
            self.print_history_warning = None
        except Exception:
            self.print_history_warning = 'Print history could not be saved. Check local storage and available disk space.'
        try:
            self.cancel_recovery.observe(serial, session, report)
        except (OSError, ValueError, TypeError):
            pass

    def link_print_history(self, serial, record, plate, path, requested_at):
        try:
            self.print_history.remember_start(serial, record, plate, path, requested_at)
        except Exception:
            self.print_history_warning = 'The print history file link could not be saved. Check local storage.'

    def record_error_event(self,event):
        safe=redact(event,self,self.gemini.saved.get('api_key',''))
        self.errors.record_event(safe)

    def record_camera_reconnect(self,status):
        self.record_history('system','Camera stream reconnecting',status['error'],payload=self.history_context(
            'monitor','camera_reconnect','The camera transport closed or exceeded its complete-frame deadline; retrying the saved source.',
            outcome='waiting',evidence={'camera_kind':status['kind'],'reconnect_count':status['reconnect_count'],'retry_seconds':status['retry_seconds']}))

    def history_context(self,*args,**kwargs):
        return history_context(self,*args,**kwargs)

    def record_history(self,*args,**kwargs):
        # A disk/log failure must not prevent a safety pause or cause a retry.
        try:
            identity=self.store.add(*args,**kwargs);self.history_warning=None;return identity
        except Exception:
            self.history_warning='Action history could not be saved. Check local storage and available disk space.'

    def collect_errors(self):
        self.collect_printer_errors()
        printer=self.printer.snapshot();camera=self.camera.snapshot()
        values=[('printer','Printer connection / control',printer.get('error')),
                ('camera','Camera unavailable',camera.get('error') if self.running else None),
                ('model','Detection model unavailable',self.detector.error),
                ('monitor','Monitoring / automatic control',self.error)]
        if self.settings.detection.engine=='ensemble':values.append(('specialist','Spaghetti specialist unavailable',self.detector.specialist.error))
        issues=[]
        if self.history_warning:
            issues.append({'key':'component:history','source':'app','category':'Action history','severity':'error',
                           'code':'PW_HISTORY_STORAGE','known':True,'title':'Action history could not be saved',
                           'message':self.history_warning,'guide_url':None,'wiki_url':None})
        if self.print_history_warning:
            issues.append({'key':'component:print-history','source':'app','category':'Print history','severity':'error',
                           'code':'PW_PRINT_HISTORY_STORAGE','known':True,'title':'Print history could not be saved',
                           'message':self.print_history_warning,'guide_url':None,'wiki_url':None})
        for key,title,message in values:
            if not message:continue
            issues.append({'key':'component:'+key,'source':'app','category':'Application component','severity':'error','code':None,'known':True,
                           'title':title,'message':redact(str(message),self,self.gemini.saved.get('api_key','')),'guide_url':None,'wiki_url':None})
        bed=self.bed_guard.snapshot()
        if bed['enabled'] and bed['holding']:
            issues.append({'key':'component:bed-not-clear','source':'app','category':'Bed-clear guard','severity':'error','code':'PW_BED_NOT_CLEAR','known':True,
                           'title':'Previous print has not been confirmed removed from the bed',
                           'message':('The new job was paused by the bed-clear guard.' if bed['pause_confirmed'] else 'Inspect the bed before this print continues.')+
                                     ' Remove the previous part. Confirm the bed clear and resume manually, or wait for verified clear frames if automatic resume is enabled.'+
                                     (' '+bed['action_error'] if bed['action_error'] else ''),'guide_url':None,'wiki_url':None})
        recovery=self.power_recovery.snapshot()
        illumination=self.automatic_light.snapshot()
        if illumination['enabled'] and illumination['error']:
            issues.append({'key':'component:automatic-light','source':'app','category':'Chamber light','severity':'warning',
                           'code':'PW_CHAMBER_LIGHT','known':True,'title':'Automatic chamber lighting needs attention',
                           'message':illumination['error'],'guide_url':None,'wiki_url':None})
        if recovery['enabled'] and recovery['error']:
            issues.append({'key':'component:power-recovery','source':'app','category':'Power recovery','severity':'error',
                           'code':'PW_POWER_RECOVERY','known':True,'title':'Power recovery needs attention',
                           'message':recovery['error'],'guide_url':None,'wiki_url':None})
        self.errors.sync('workspace','app',issues,fresh=True)

    def check_print_guards(self):
        self.check_power_recovery()
        self.check_bed_guard()
        self.check_automatic_light()

    def check_automatic_light(self):
        self.automatic_light.context(self.settings.printer.serial,self.settings.lighting)
        if not self.settings.lighting.enabled:return
        # Illumination yields to connection changes and print-control actions.
        if not self.lifecycle_lock.acquire(blocking=False):return
        try:
            printer=self.printer.snapshot();command_lock=getattr(self.printer,'command_lock',None)
            busy=self.action_in_progress or bool(command_lock and command_lock.locked())
            request=self.automatic_light.observe(printer,busy=busy)
            if not request:return
            reason='The active print reports its chamber light off and Keep chamber light on is enabled.'
            payload=self.history_context('lighting','light_on',reason,printer=printer,outcome='requested',evidence={'reported_light':'off'})
            self.record_history('action','Automatic chamber light-on requested',reason,payload=payload)
            error=None
            try:
                def dispatch(send):
                    self.automatic_light.authorize(request,self.printer.snapshot(),busy=self.action_in_progress)
                    return send()
                result=self.printer.command('light_on',dispatch=dispatch)
                self.record_history('action','Automatic chamber light-on delivered',result['message'],payload=history_result(
                    payload,'confirmed' if result.get('confirmed') else 'delivered',message=result['message'],confirmed=result.get('confirmed')))
            except Exception as problem:
                error=redact(str(problem),self,self.gemini.saved.get('api_key',''))
                self.record_history('system','Automatic chamber lighting needs attention',error,payload=history_result(payload,'unconfirmed',message=error,confirmed=False))
            finally:self.automatic_light.finish(request,error=error)
        finally:self.lifecycle_lock.release()

    def configure_lighting(self,enabled):
        with self.lifecycle_lock,self.lock:
            settings=self.settings.model_copy(deep=True);settings.lighting.enabled=enabled
            save_settings(settings);self.settings=settings
            self.automatic_light.context(settings.printer.serial,settings.lighting)
        self.record_history('system','Automatic chamber lighting '+('enabled' if enabled else 'disabled'),
            'Keep the chamber light on for active and paused jobs.' if enabled else 'Automatic light-on is disabled.',
            payload=self.history_context('lighting','configure_lighting','User changed the saved automatic-light preference.',outcome='enabled' if enabled else 'disabled'))
        return {'settings':self.settings.lighting.model_dump(),'status':self.automatic_light.snapshot()}

    def power_recovery_fault(self):
        return bool(self.policy.latched or self.bed_guard.holding() or self.error)

    def check_power_recovery(self):
        command_lock=getattr(self.printer,'command_lock',None)
        if command_lock and command_lock.locked():return
        self.power_recovery.context(self.settings.printer.serial,self.settings.power_recovery)
        printer=self.printer.snapshot()
        request=self.power_recovery.observe(printer,other_fault=self.power_recovery_fault() or self.action_in_progress)
        state=self.power_recovery.snapshot()
        history_phase=(state['phase'],tuple(state.get('blockers',[])))
        if history_phase!=self.recovery_history_phase:
            self.recovery_history_phase=history_phase
            if (state['pending'] or state['phase']=='resumed') and not request:
                evidence={key:state.get(key) for key in ['phase','filename','saved_progress','saved_layer','power_loss_confirmed','stable_reports','stable_seconds','current_progress','current_layer','current_total_layers','blockers','temperatures','saved_heater_targets','attempt_count','max_attempts','next_retry_at','retry_seconds','last_error']}
                payload=self.history_context('power_recovery','recovery',state['message'],printer=printer,evidence=evidence,
                                             outcome='confirmed' if state['phase']=='resumed' else 'blocked' if state['phase'] in {'blocked','attention'} else 'waiting')
                self.record_history('system','Power recovery: '+state['phase'].replace('_',' '),state['message'],payload=payload)
        if not request:return
        if request['action']=='refresh_status':
            error=None
            try:self.printer.request_status()
            except Exception as problem:error=redact(str(problem),self,self.gemini.saved.get('api_key',''))
            self.power_recovery.refresh_result(request,error)
            self.record_history('system','Power-recovery status refresh',error or 'Requesting fresh printer reports before a retry decision. No Resume was sent.',
                payload=self.history_context('power_recovery','refresh_status','The retry delay elapsed; refresh the same job’s current state before deciding whether Resume is still needed.',printer=printer,
                    outcome='unconfirmed' if error else 'requested',evidence=state))
            return
        action='resume'
        reason=('A saved interrupted job has the active firmware power-loss prompt and stable restored progress.' if state['attempt_count']==1 else
                'The retry delay elapsed and fresh repeated reports still show the same restored job paused on the power-loss prompt.')+' Send only Bambu Studio’s standard Resume; firmware controls recovery.'
        payload=self.history_context('power_recovery',action,reason,
            printer=printer,evidence={**state,'required_stable_seconds':self.settings.power_recovery.stable_seconds,
                                     'required_stable_reports':self.settings.power_recovery.stable_reports},outcome='requested')
        self.record_history('action',f"Power-recovery Resume attempt {state['attempt_count']}/{state['max_attempts']} requested",payload['history']['reason'],payload=payload)
        outcome=None;error=None
        try:
            with self.lifecycle_lock:
                with self.lock:
                    if self.action_in_progress:raise RuntimeError('Another printer action is in progress.')
                    self.armed=False;self.action_generation+=1;self.action_in_progress=True
                try:
                    def dispatch(send):
                        self.power_recovery.authorize(request,self.printer.snapshot(),other_fault=self.power_recovery_fault())
                        return send()
                    outcome=self.printer.command('resume',dispatch=dispatch,isolated=True)
                finally:self.action_in_progress=False
            self.record_history('action','Power-recovery '+action,outcome['message'],payload=history_result(payload,'confirmed' if outcome.get('confirmed') else 'unconfirmed',message=outcome['message'],confirmed=outcome.get('confirmed')))
        except Exception as problem:
            error=redact(str(problem),self,self.gemini.saved.get('api_key',''))
            self.record_history('error','Power-recovery '+action+' needs attention',error,payload=history_result(payload,'unconfirmed',message=error,confirmed=False))
        finally:self.power_recovery.finish(request,outcome,error)

    def configure_power_recovery(self,values):
        with self.lifecycle_lock,self.lock:
            settings=self.settings.model_copy(deep=True);settings.power_recovery=values
            save_settings(settings);self.settings=settings
            self.power_recovery.context(settings.printer.serial,values)
        return self.power_recovery.snapshot()

    def check_bed_guard(self):
        self.bed_guard.context(self.settings.printer.serial,self.camera_fingerprint(),self.settings.bed_guard)
        printer=self.printer.snapshot()
        recovering=self.power_recovery.protecting_interrupted_job()
        image,sequence,captured=self.camera.latest() if self.running and self.bed_guard.needs_frame(printer,recovering=recovering) else (None,None,0)
        def faults(current):
            return bool(current.get('telemetry',{}).get('health',{}).get('issue_count') or self.policy.latched or self.error
                        or self.detector.status!='ready' or (self.settings.detection.engine=='ensemble' and self.detector.specialist.status!='ready'))
        other_fault=faults(printer) or self.action_in_progress
        previous=self.bed_guard.snapshot()
        request=self.bed_guard.observe(printer,image=image,sequence=sequence,captured=captured,
                                       monitoring=self.running and self.settings.bed_guard.enabled,other_fault=other_fault,
                                       recovering=recovering)
        state=self.bed_guard.snapshot()
        if state['enabled'] and state['check_state'] in {'passed','blocked','skipped'} and (
                state['check_id']!=previous['check_id'] or state['check_state']!=previous['check_state']):
            reason=('The pre-print window had ended before an empty-bed check could be made.' if state['check_state']=='skipped' else
                    'Startup clearance accepted for the new job.' if state['check_state']=='passed' else state['visual'].get('message','Bed clearance could not be confirmed.'))
            self.record_history('system','Bed startup check: '+state['check_state'],reason,payload=self.history_context(
                'bed_guard','check',reason,printer=printer,evidence=bed_evidence(state,self.settings.bed_guard),outcome=state['check_state']))
        if not request:return
        reason=('The new print started without verified bed clearance.' if request['action']=='pause' else
                'The bed matched its empty reference for the configured frames and duration after this guard paused the job.')
        payload=self.history_context('bed_guard',request['action'],reason,printer=printer,
            evidence=bed_evidence(state,self.settings.bed_guard),outcome='requested')
        self.record_history('action','Bed-clear guard '+request['action']+' requested',reason,payload=payload)
        outcome=None;error=None
        try:
            with self.lifecycle_lock:
                with self.lock:
                    if not self.running or self.action_in_progress:raise RuntimeError('Bed-clear action withdrawn: monitoring stopped or another action is in progress.')
                    self.armed=False;self.action_generation+=1;self.action_in_progress=True
                try:
                    def dispatch(send):
                        current=self.printer.snapshot()
                        if not self.running:raise RuntimeError('Monitoring stopped before the bed-clear command could be sent.')
                        self.bed_guard.authorize(request,current,other_fault=faults(current))
                        return send()
                    outcome=self.printer.command(request['action'],dispatch=dispatch)
                finally:self.action_in_progress=False
            self.record_history('action','Bed-clear guard '+request['action'],outcome['message'],payload=history_result(payload,'confirmed' if outcome.get('confirmed') else 'unconfirmed',message=outcome['message'],confirmed=outcome.get('confirmed')))
        except Exception as problem:
            error=redact(str(problem),self,self.gemini.saved.get('api_key',''))
            self.record_history('error','Bed-clear guard command could not be confirmed',error,payload=history_result(payload,'unconfirmed',message=error,confirmed=False))
        finally:self.bed_guard.finish(request,outcome,error)

    def check_bed_before_start(self):
        self.bed_guard.context(self.settings.printer.serial,self.camera_fingerprint(),self.settings.bed_guard)
        image,sequence,captured=self.camera.latest() if self.running and self.bed_guard.needs_start_frame() else (None,None,0)
        printer=self.printer.snapshot()
        try:self.bed_guard.check_start(printer,image=image,sequence=sequence,captured=captured,monitoring=self.running)
        except ValueError as error:
            self.record_history('warning','Print start blocked by bed guard',str(error),payload=self.history_context(
                'bed_guard','check',str(error),printer=printer,evidence=bed_evidence(self.bed_guard.snapshot(),self.settings.bed_guard),outcome='blocked'))
            raise
        if self.settings.bed_guard.enabled:
            reason='Bed clearance accepted immediately before the local print start.'
            self.record_history('system','Pre-print bed check passed',reason,payload=self.history_context(
                'bed_guard','check',reason,printer=printer,evidence=bed_evidence(self.bed_guard.snapshot(),self.settings.bed_guard),outcome='passed'))

    def configure_bed_guard(self,values):
        with self.lifecycle_lock,self.lock:
            settings=self.settings.model_copy(deep=True)
            settings.bed_guard=values
            save_settings(settings);self.settings=settings
            self.bed_guard.context(settings.printer.serial,self.camera_fingerprint(),values)
        return self.bed_guard.snapshot()

    def restore_cloud(self):
        with self.lifecycle_lock:
            try:
                self.cloud.restore_online()
            except (ValueError, RuntimeError) as error:
                self.record_history("warning", "Remembered Cloud login needs attention", str(error))

    def keep_connections(self):
        self.restore_cloud()
        while not self.connection_stop.is_set():
            with self.lifecycle_lock:
                self.maintain_connections()
            self.connection_stop.wait(2)

    def maintain_connections(self):
        now = time.monotonic()
        config = self.settings.printer
        cloud = self.cloud.status()
        if (config.connection_mode == "cloud" and self.cloud.saved.get("auto_login") and not cloud["authenticated"]
                and not cloud["challenge"] and now >= self.next_cloud_restore_at):
            self.next_cloud_restore_at = now+120
            try:self.cloud.restore_online()
            except (ValueError,RuntimeError):pass
            cloud = self.cloud.status()
        ready = bool(config.serial and (cloud["authenticated"] if config.connection_mode == "cloud" else config.host and config.access_code))
        expired = self.printer.auth_expires_at is not None and self.printer.auth_expires_at <= time.time()
        reconnect_lan = config.connection_mode == "lan" and self.printer.lan_reconnect_needed()
        if config.auto_connect and ready and (self.printer.client is None or expired or reconnect_lan) and now >= self.next_connect_at:
            self.next_connect_at = now+15
            try:self.connect_printer()
            except (ValueError,RuntimeError,OSError) as error:
                self.printer.error = str(error)
                if self.printer.connection_error_kind in {'credentials','certificate'}:self.next_connect_at=time.monotonic()+60
        camera = self.settings.camera
        camera_ready = (camera.kind == "usb" or (camera.kind in {"snapshot","stream"} and camera.url)
                        or (camera.kind == "bambu" and config.serial and config.access_code))
        if config.connection_mode == "cloud" and config.auto_connect and not cloud["authenticated"]:
            camera_ready = False  # Keep account settings available until the remembered login is ready.
        if self.auto_monitor_pending and camera.auto_start and camera_ready and self.detector.status == "ready":
            specialist_ready = self.settings.detection.engine != "ensemble" or self.detector.specialist.status == "ready"
            if specialist_ready:
                # One startup attempt. A failed source remains available for a manual retry.
                self.auto_monitor_pending = False
                try:self.start()
                except (ValueError,RuntimeError,OSError) as error:self.error = str(error)

    def require_idle(self):
        if self.running or self.action_in_progress or (self.thread and self.thread.is_alive()):
            raise ValueError("Stop monitoring before changing your cloud account or selected printer.")

    def prepare_cloud_change(self):
        self.require_idle()
        with self.lock:
            self.armed = False
            self.action_generation += 1
        if self.printer.config.connection_mode == "cloud":
            self.printer.disconnect()

    def connect_printer(self):
        with self.lock:
            self.armed = False
            self.action_generation += 1
        config = self.settings.printer
        auth = self.cloud.credentials() if config.connection_mode == "cloud" else None
        if auth:
            self.cloud.device(config.serial)  # The selected device must belong to the current account.
        return self.printer.connect(config, cloud=auth)

    def select_cloud_printer(self, serial: str, mode: str):
        self.require_idle()
        device = self.cloud.device(serial)
        values = self.settings.model_dump()
        previous = self.settings.printer
        values["printer"].update({"serial": serial, "connection_mode": mode,
                                  "host": previous.host if previous.serial == serial else "",
                                  "access_code": (previous.access_code if previous.serial == serial else "") or device.get("dev_access_code") or ""})
        # Validate before disconnecting or saving. Importing a device never starts a print or camera.
        updated = Settings.model_validate(values)
        self.printer.disconnect()
        save_settings(updated)
        self.settings = updated
        with self.lock:
            self.armed = False
            self.action_generation += 1
        self.record_history("system", "Cloud printer selected", "Printer connection settings imported. Connect when ready.")
        return public_settings(updated)

    def configure(self, values: dict):
        if self.running:
            raise ValueError("Stop monitoring before changing settings.")
        # Partial saves must retain every field the user did not edit.
        merged = self.settings.model_dump()
        for section, patch in values.items():
            if section in merged:
                if not isinstance(patch, dict):raise ValueError("Settings sections must contain named fields.")
                merged[section].update(patch)
        if merged["printer"]["serial"] != self.settings.printer.serial and not values.get("printer",{}).get("access_code"):
            merged["printer"]["access_code"] = ""
        values = merged
        if not values["printer"].get("access_code"):
            values["printer"]["access_code"] = self.settings.printer.access_code if values["printer"]["serial"] == self.settings.printer.serial else ""
        if values["learning"].get("profile") != self.settings.learning.profile:
            raise ValueError("Change camera profiles in Learning while monitoring is stopped.")
        updated = Settings.model_validate(values)
        if updated.detection.pause_confidence < updated.detection.confidence:
            raise ValueError("Pause confidence must be at least the detection confidence.")
        camera_changed = (updated.camera.model_dump(exclude={"auto_start","browser_device_label"}) != self.settings.camera.model_dump(exclude={"auto_start","browser_device_label"}) or updated.printer.serial != self.settings.printer.serial
                          or updated.printer.host != self.settings.printer.host or updated.detection.roi != self.settings.detection.roi)
        if (camera_changed or updated.detection != self.settings.detection) and self.detector.checkpoint_version != "base":
            self.activate_model("base")
            self.training.warning = "Camera or detector settings changed. Using the original detector; build and check a candidate for the new view/settings."
        printer_changed = updated.printer.model_dump(exclude={"auto_connect"}) != self.settings.printer.model_dump(exclude={"auto_connect"})
        if printer_changed:
            self.printer.disconnect()
        save_settings(updated)
        self.settings = updated
        self.armed = False
        self.bed_guard.context(self.settings.printer.serial,self.camera_fingerprint(),self.settings.bed_guard)
        self.power_recovery.context(self.settings.printer.serial,self.settings.power_recovery)
        self.launch()
        self.record_history("system", "Settings saved", "Printer connection changed; reconnect when ready." if printer_changed else "Your settings are remembered on this machine.")
        return public_settings(updated)

    def discover_camera(self, force=False):
        if self.running:
            raise ValueError("Stop monitoring before finding the printer IP.")
        config = self.settings.printer
        if config.host and not force:
            return public_settings(self.settings)
        if not config.serial:
            raise ValueError("Select your Cloud printer or enter its serial number before finding its IP.")
        host = discover_printer(config.serial)
        if not host:
            raise ValueError("P1S was not found on this network. Keep the Mac and printer on the same Wi-Fi/LAN, allow local network access, or enter its IP from the printer’s Network screen. LAN Only mode can stay off.")
        updated = self.settings.model_copy(deep=True)
        updated.printer.host = host
        if not updated.printer.access_code and self.cloud.status()["authenticated"]:
            updated.printer.access_code = self.cloud.device(config.serial).get("dev_access_code") or ""
        if host != config.host and self.detector.checkpoint_version != "base":
            self.activate_model("base")
            self.training.warning = "Printer address changed. Check a candidate for this camera view before using a trained detector."
        save_settings(updated)
        self.settings = updated
        self.armed = False
        self.record_history("system", "Printer IP saved", "Found the selected printer on your local network. Cloud mode is unchanged.")
        return public_settings(updated)

    def start(self):
        if self.running:
            return
        if self.training.active:
            raise ValueError("Wait for local training to finish before starting live monitoring.")
        if self.videos.active:
            raise ValueError("Stop the video test before starting live printer monitoring.")
        if self.thread and self.thread.is_alive():
            raise RuntimeError("The previous monitoring session is still finishing. Wait before restarting.")
        if self.detector.status != "ready":
            raise ValueError(self.detector.error or "Model is still loading. Wait for it to become ready.")
        if self.settings.detection.engine == "ensemble" and self.detector.specialist.status != "ready":
            raise ValueError(self.detector.specialist.error or "The spaghetti specialist is still loading. Wait for Ensemble ready.")
        if self.settings.camera.kind == "bambu" and not self.settings.printer.host:
            self.discover_camera()
        self.camera.start(self.settings.camera, self.settings.printer)
        with self.lock:
            self.stop_event = threading.Event()
            self.running = True
            self.armed = False
            self.action_generation += 1
            self.started_at = time.time()
            self.learning_session = uuid.uuid4().hex
            self.frame_count = 0
            self.result = self.annotated = None
            self.result_at = 0
            self.error = None
            self.policy.reset(time.monotonic())
            self.review.reset()
            self.policy_state = {}
            self.thread = threading.Thread(target=self._loop, name="printwatch-inference", daemon=True)
            self.thread.start()
        self.record_history("system", "Monitoring started", f"Camera: {self.settings.camera.kind}. Auto-pause is disarmed.",
                            payload=self.history_context('monitor','start','Camera monitoring was started.',outcome='enabled',evidence={'engine':self.settings.detection.engine}))

    def stop(self):
        self.auto_monitor_pending = False
        was_running = self.running
        with self.lock:
            self.armed = False
            self.action_generation += 1
            self.running = False
            self.stop_event.set()
        self.camera.stop()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=25)
            if self.thread.is_alive():
                raise RuntimeError("Inference is still finishing. Wait before restarting monitoring.")
        self.thread = None
        if was_running:
            self.record_history("system", "Monitoring stopped", "Auto-pause disarmed. Printer state is unchanged.",
                                payload=self.history_context('monitor','stop','Camera monitoring was stopped.',outcome='disabled'))

    def set_armed(self, enabled: bool, *, automatic=False):
        with self.lock:
            if enabled:
                if not self.running or not self.camera.snapshot()["fresh"] or not self.result_at or time.monotonic() - self.result_at > 10:
                    raise ValueError("Start monitoring and wait for a fresh analyzed camera frame before arming auto-pause.")
                if not self.printer.snapshot()["fresh"]:
                    raise ValueError("Connect the printer and wait for fresh printer status before arming auto-pause.")
                if self.printer.snapshot()["state"] != "RUNNING":
                    raise ValueError("Start a supervised print before arming auto-pause. The printer must report RUNNING.")
                controls = self.printer.snapshot().get("control", {})
                if controls.get("blocked"):
                    raise ValueError(controls["reason"])
                if self.settings.detection.first_layer_guard and live_stage(self.printer.snapshot()) != "later":
                    raise ValueError("Early-layer guard: alerts only on layers 1–3 or when the layer is unknown. Wait for a fresh layer above 3 before arming auto-pause.")
                if self.action_in_progress:
                    raise ValueError("Wait for the current printer action to finish.")
                if not self.settings.detection.pause_classes:
                    raise ValueError("Select at least one failure class for auto-pause in Settings.")
                self.policy.reset(time.monotonic())
                self.policy_state = {}
            self.armed = enabled
            self.action_generation += 1
        self.record_history("system", "Auto-pause armed" if enabled else "Auto-pause disarmed",
                       "A sustained detection can pause a RUNNING print." if enabled else "Detections will be recorded without automatic printer commands.",
                       payload=self.history_context('monitor','arm' if enabled else 'disarm',
                           'Always auto-arm preference and readiness checks passed.' if automatic else 'Manual or app-requested arming change.',outcome='enabled' if enabled else 'disabled'))

    def configure_auto_arm(self, enabled: bool):
        with self.lifecycle_lock, self.lock:
            settings = self.settings.model_copy(deep=True)
            settings.detection.auto_arm = enabled
            save_settings(settings)
            self.settings = settings
            if not enabled:
                self.armed = False
                self.action_generation += 1
        self.record_history("system", "Always auto-arm enabled" if enabled else "Always auto-arm disabled",
                       "Arms automatically when monitoring, printer status and layer guards are ready." if enabled else "Automatic arming is off. You can arm manually.",
                       payload=self.history_context('monitor','auto_arm','The always-auto-arm preference was changed.',outcome='enabled' if enabled else 'disabled'))
        return {"enabled": enabled, "armed": self.armed}

    def maybe_auto_arm(self):
        """Reuse manual arming guards; never retry a latched action on the same job."""
        with self.lock:
            printer = self.printer.snapshot()
            if printer.get("fresh"):
                raw = printer.get("telemetry", {}).get("reported", {})
                job = (self.settings.printer.serial, printer.get("filename"), raw.get("task_id"), raw.get("subtask_id"))
                if printer.get("state") in {"IDLE", "FINISH", "FAILED"}:
                    self.auto_arm_job_finished = True
                elif printer.get("state") == "RUNNING":
                    if self.auto_arm_job is None:
                        self.auto_arm_job = job
                        self.auto_arm_job_finished = False
                    elif (self.auto_arm_job != job or self.auto_arm_job_finished) and not self.action_in_progress:
                        self.auto_arm_job = job
                        self.auto_arm_job_finished = False
                        self.policy.reset(time.monotonic())
                        self.policy_state = {}
                        self.armed = False
                        self.action_generation += 1
            command_lock = getattr(self.printer, "command_lock", None)
            if (not self.settings.detection.auto_arm or self.armed or self.policy.latched or self.action_in_progress or self.bed_guard.holding()
                    or (command_lock and command_lock.locked())):
                return
            try:
                self.set_armed(True,automatic=True)
            except ValueError:
                pass

    def reset_alert(self):
        with self.lock:
            if self.action_in_progress:
                raise ValueError("Wait for the current printer action to finish.")
            self.armed = False
            self.action_generation += 1
            self.policy.reset(time.monotonic())
            self.policy_state = {}
        self.record_history("system", "Alert acknowledged", "Automatic arming resumes when ready." if self.settings.detection.auto_arm else "Auto-pause remains disarmed. Arm it again when ready.",
                            payload=self.history_context('monitor','acknowledge','User acknowledged the detection alert.',outcome='recorded'))

    def _loop(self):
        last_sequence = -1
        while not self.stop_event.is_set():
            cycle_start = time.monotonic()
            self.maybe_auto_arm()
            image, sequence, captured = self.camera.latest()
            camera_fresh = captured and cycle_start - captured < 10
            controls_blocked = self.printer.snapshot().get("control", {}).get("blocked", False)
            if not camera_fresh or (self.armed and (not self.printer.snapshot()["fresh"] or controls_blocked)):
                with self.lock:
                    self.policy.clear_streak()
                    self.review.reset()
                    if self.armed:
                        self.armed = False
                        self.record_history("warning", "Auto-pause disarmed: control unavailable" if controls_blocked else "Auto-pause disarmed: connection lost",
                                       "Printer requires signed commands. Monitoring continues without automatic controls." if controls_blocked else "A fresh camera frame and printer status are required. Re-arm after reconnecting.",
                                       payload=self.history_context('monitor','disarm','Printer controls became unavailable.' if controls_blocked else 'Camera or printer status became stale.',outcome='disabled',evidence={'camera_fresh':bool(camera_fresh),'control_blocked':controls_blocked}))
            if image is not None and sequence != last_sequence and camera_fresh:
                last_sequence = sequence
                try:
                    detection_settings = self.settings.detection.model_copy(deep=True)
                    printer = self.printer.snapshot()
                    detection_settings.stage = live_stage(printer)
                    result, annotated = self.detector.predict(image, detection_settings)
                    sample_id = self.collect_example(image,result,source="live",session=self.learning_session)
                    result["learning_example_id"] = sample_id
                    with self.lock:
                        now = time.monotonic()
                        result["review"] = self.review.evaluate(result, now, detection_settings.interval_seconds)
                        annotated = annotate_review(annotated, result["review"])
                        self.result, self.annotated = result, annotated
                        self.result_at = now
                        self.frame_count += 1
                        self.error = None
                        # Inference may take long enough that the captured frame is now stale.
                        fresh = now - captured < 10
                        if not fresh:
                            self.policy.clear_streak()
                            if self.armed:
                                self.armed = False
                                self.record_history("warning", "Auto-pause disarmed: slow inference", "The analyzed frame is older than 10 seconds. Lower input size or use CPU/MPS settings appropriate for your machine.",
                                                    payload=self.history_context('monitor','disarm','The analyzed camera frame was older than 10 seconds.',outcome='disabled',evidence={'frame_age_seconds':round(now-captured,2)}))
                        else:
                            self.maybe_auto_arm()
                        decision = self.policy.evaluate(result["detections"] if fresh else [], now, detection_settings)
                        self.policy_state = decision
                        confirmed = decision["confirmed"] and not self.policy.latched
                        execute = bool(confirmed and self.armed and self.running and fresh and not self.bed_guard.holding() and self.printer.snapshot()["fresh"]
                                       and self.printer.snapshot()["state"] == "RUNNING")
                        generation = self.action_generation
                        was_armed=self.armed
                        if confirmed:
                            self.policy.latched = True
                            self.policy_state["latched"] = True
                            self.action_in_progress = execute
                            self.armed = False  # One action attempt per arming, even if acknowledgement fails.
                    if confirmed:
                        evidence=detection_evidence(decision,result['detections'],detection_settings,captured,now)
                        reason=f"{decision['class']} met the configured confidence, frame-count and duration rules."
                        blockers=[]
                        if not was_armed:blockers.append('Auto-pause was disarmed.')
                        if not self.running:blockers.append('Monitoring was stopped.')
                        if not fresh:blockers.append('The camera frame was stale.')
                        if self.bed_guard.holding():blockers.append('The bed guard was holding this job.')
                        current_printer=self.printer.snapshot()
                        if not current_printer.get('fresh'):blockers.append('Printer status was stale.')
                        if current_printer.get('state')!='RUNNING':blockers.append('Printer was not RUNNING.')
                        evidence['command_blockers']=blockers;evidence['armed_at_trigger']=was_armed
                        payload=self.history_context('detection','pause',reason,printer=printer,evidence=evidence,outcome='triggered' if execute else 'recorded')
                        self.record_history("detection", f"Sustained {decision['class']} detected",
                                       f"{decision['streak']} frames over {decision['duration_seconds']}s. " +
                                       ("Requesting printer pause." if execute else "Recorded only; no automatic printer command. "+' '.join(blockers)), annotated, {**result,**payload})
                    if execute:
                        self.record_history('action','Automatic pause requested',reason,payload=history_result(payload,'requested'))
                        try:
                            def guarded_send(send):
                                with self.lock:
                                    if not self.running or generation != self.action_generation:
                                        raise RuntimeError("Pending automatic pause was withdrawn because monitoring or arming changed.")
                                    if self.settings.detection.first_layer_guard and live_stage(self.printer.snapshot()) != "later":
                                        raise RuntimeError("Automatic pause withdrawn: early or unknown printer layer. Inspect the print and pause manually if needed.")
                                    return send()
                            outcome = self.printer.command("pause", dispatch=guarded_send)
                            self.record_history("action", "Auto-pause confirmed", outcome["message"], annotated,history_result(payload,'confirmed' if outcome.get('confirmed') else 'unconfirmed',message=outcome['message'],confirmed=outcome.get('confirmed')))
                        except Exception as error:
                            self.error = str(error)
                            self.record_history("error", "Auto-pause could not be confirmed", str(error), annotated,history_result(payload,'unconfirmed',message=str(error),confirmed=False))
                        finally:
                            self.action_in_progress = False
                except Exception as error:
                    with self.lock:
                        previously_ok = self.error is None
                        self.error = str(error)
                        self.armed = False
                        self.policy.clear_streak()
                    if previously_ok:
                        self.record_history("error", "Detection interrupted", "Auto-pause disarmed. " + str(error),
                                            payload=self.history_context('monitor','disarm',str(error),outcome='disabled'))
            self.stop_event.wait(max(0.1, self.settings.detection.interval_seconds - (time.monotonic() - cycle_start)))

    def snapshot(self):
        with self.lock:
            model_status, model_error = self.detector.status, self.detector.error
            if self.settings.detection.engine == "ensemble" and model_status == "ready" and self.detector.specialist.status != "ready":
                model_status = "loading" if self.detector.specialist.status in {"not_loaded", "loading"} else "error"
                model_error = self.detector.specialist.error
            return {
                "settings": public_settings(self.settings),
                "model": {"status": model_status, "error": model_error, "classes": self.detector.names,
                          "engine": self.settings.detection.engine, "specialist": self.detector.specialist.status,
                          "version": "ensemble-2", "checkpoint":self.detector.checkpoint_version},
                "monitor": {"running": self.running, "armed": self.armed, "started_at": self.started_at, "frame_count": self.frame_count,
                            "result_age_seconds": round(time.monotonic() - self.result_at, 1) if self.result_at else None,
                            "error": self.error, "policy": dict(self.policy_state), "action_in_progress": self.action_in_progress},
                "camera": self.camera.snapshot(), "printer": self.printer.snapshot(), "result": self.result,
                "print_preview": self.current_preview.snapshot(self.printer.snapshot(), self.settings.printer, self.print_files),
                "errors": self.errors.summary(self.printer.snapshot(),self.settings.printer.serial),
                "bed_guard": self.bed_guard.snapshot(),
                "power_recovery": self.power_recovery.snapshot(),
                "automatic_light": self.automatic_light.snapshot(),
                "cloud": self.cloud.status(),
            }

    def collect_example(self,image,result,*,source,session,at=None,force=False):
        if not self.settings.learning.enabled and not force:
            return None
        try:
            return self.examples.capture(image,result,profile=self.settings.learning.profile,source=source,session=session,
                                         at=at,interval=self.settings.learning.interval_seconds,force=force)
        except Exception:
            self.examples.warning = "Could not save a learning frame. Live detection and printer safeguards continue unchanged. Check local storage."
            return None

    def activate_model(self,version):
        self.require_idle()
        if self.videos.active:
            raise ValueError("Finish the video test before changing models.")
        self.training.activate(version,self.settings.learning.profile,self.settings.detection,self.camera_fingerprint())
        self.armed = False
        self.result = self.annotated = None
        self.result_at = 0
        self.policy.reset(time.monotonic())
        self.review.reset()
        self.record_history("system","Detection model changed","Using the original model." if version=="base" else "Using a locally trained candidate that passed its frozen print-group test. Auto-pause remains disarmed.")

    def camera_fingerprint(self):
        camera = self.settings.camera
        values = [camera.model_dump(exclude={"auto_start","browser_device_label"}),self.settings.detection.roi,
                  self.settings.printer.host if camera.kind=="bambu" else "",
                  self.settings.printer.serial if camera.kind=="bambu" else ""]
        return hashlib.sha256(json.dumps(values,sort_keys=True).encode()).hexdigest()

    def close(self):
        self.connection_stop.set()
        self.bed_guard.close()
        if self.cloud_restore_thread and self.cloud_restore_thread.is_alive():
            self.cloud_restore_thread.join(timeout=50)
        self.training.close()
        self.slicing.close()
        self.print_files.close()
        self.videos.close()
        self.stop()
        self.printer.disconnect()
        self.print_history.close()
        self.errors.close()
        self.cloud.close()
        self.gemini.close()
        self.store.close()
        self.examples.close()

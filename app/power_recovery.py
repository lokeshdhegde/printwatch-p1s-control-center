"""Bounded Resume recovery using fresh firmware reports before every attempt.

03008007 is the firmware's unfinished-job-after-power-loss prompt. A reconnect,
elapsed timer, or cached progress alone is never evidence of power recovery.
"""
from __future__ import annotations

import hashlib
import html
import json
import posixpath
import re
import threading
import time
import unicodedata
import uuid
from pathlib import Path
from urllib.parse import unquote

from app.print_files import atomic_json
from app.telemetry import integer, number
from app.recovery_protocol import POWER_LOSS_PROMPT, power_loss_resume_body

MAX_BOOKMARK_AGE = 24 * 60 * 60
FIELD_MAX_AGE = 90
THERMAL_MAX_AGE = 30
THERMAL_FIELDS = ('nozzle_temper','nozzle_target_temper','bed_temper','bed_target_temper')
RECOVERY_BUSY_STAGES = {1,2,3,4,7,8,9,10,11,12,13,14,15,18,19,22,24,25,29,31,36,37,38,54}


def print_name(value):
    """A restored P1 file may replace its title with /cache/title.gcode.3mf.

    Only representation differences are removed; no fuzzy/substring matching.
    """
    value=unicodedata.normalize('NFC',html.unescape(unquote(str(value)))).replace('\\','/')
    name=posixpath.basename(value).strip()
    return re.sub(r'(?i)(?:\.gcode\.3mf|\.3mf|\.gcode|\.gco)$','',name)


def specific_name(value):
    name=print_name(value)
    if not name or re.fullmatch(r'(?i)(?:plate[_ -]?\d+|no active print|unknown|untitled)',name):return None
    return name


class PowerRecovery:
    def __init__(self, directory):
        self.root=Path(directory);self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.lock=threading.RLock();self.scope=None;self.path=None;self.config=None;self.data={}
        self.phase='off';self.message='Power recovery auto-resume is off.'
        self.stable_since=None;self.stable_count=0;self.last_sample=None;self.stable_session=None
        self.ticket=None;self.action_in_progress=False
        self.blockers=[];self.current_progress=None;self.current_layer=None;self.current_total_layers=None
        self.temperatures={}
        self.refresh=None;self.next_refresh=0

    def context(self, serial, config):
        scope=hashlib.sha256(str(serial).encode()).hexdigest()[:24]
        with self.lock:
            changed=self.config is not None and self.config!=config
            self.config=config.model_copy(deep=True)
            if self.scope!=scope:
                self.scope=scope;self.path=self.root/(scope+'.json');self.data={}
                self.blockers=[];self.current_progress=None;self.current_layer=None;self.current_total_layers=None
                self.temperatures={}
                self.refresh=None;self.next_refresh=0
                if self.path.exists():
                    try:self.data=json.loads(self.path.read_text())
                    except (OSError,ValueError):self.data={}
                self.ticket=None;self.action_in_progress=False;self._reset_stable()
                if self.data.get('bookmark') and not self.data.get('pending'):
                    # An app restart cannot tell us what happened while it was
                    # absent. Require the printer's explicit power-loss prompt.
                    self._begin_interruption()
            if not config.enabled:
                if self.data:self.data={};self._save()
                self.ticket=None;self.action_in_progress=False;self._reset_stable()
                self.refresh=None
                self.blockers=[]
                self.phase='off';self.message='Power recovery auto-resume is off.'
            elif changed:
                self.ticket=None;self.action_in_progress=False;self._reset_stable()
                self.refresh=None
                if self.data.get('exhausted') and self._attempts()<config.max_attempts:
                    self.data.pop('exhausted',None);self.data['error']=None;self._save()

    def _save(self):
        if self.path:atomic_json(self.path,self.data)

    def _reset_stable(self):
        self.stable_since=None;self.stable_count=0;self.last_sample=None;self.stable_session=None

    @staticmethod
    def _raw(printer):return printer.get('telemetry',{}).get('reported',{})

    @staticmethod
    def _fresh_fields(printer, *keys):
        ages=printer.get('report_meta',{}).get('field_ages',{})
        return all(type(ages.get(key)) in {int,float} and 0<=ages[key]<FIELD_MAX_AGE for key in keys)

    def _identity(self, printer):
        raw=self._raw(printer)
        return {key:str(raw[key])[:512] for key in ('subtask_name','gcode_file','task_id','subtask_id','job_id')
                if type(raw.get(key)) in {str,int} and raw.get(key) not in {'',0,'0'} and self._fresh_fields(printer,key)}

    def _identity_problem(self, printer):
        before=self.data.get('bookmark',{}).get('identity',{});after=self._identity(printer)
        if not before:return 'No saved running-job identity is available. Inspect the print and resume manually.'
        # Real nonzero task identifiers still have to agree. LAN jobs commonly
        # report zero IDs, so an exact normalized, non-generic file name is needed.
        for key in ('task_id','subtask_id','job_id'):
            if key in before and key in after and before[key]!=after[key]:
                return 'The restored '+key.replace('_',' ')+' differs from the saved interrupted job.'
        names=('subtask_name','gcode_file')
        for key in names:
            if key in before and key in after:
                original=specific_name(before[key]);restored=specific_name(after[key])
                if original and restored and original!=restored:
                    return 'The restored '+('print title' if key=='subtask_name' else 'filename')+' differs from the saved interrupted job.'
        old_names={name for key in names if key in before and (name:=specific_name(before[key]))}
        new_names={name for key in names if key in after and (name:=specific_name(after[key]))}
        if not new_names:return 'Waiting for a fresh, specific restored print title or filename; a generic plate name alone is insufficient.'
        if old_names&new_names:return None
        return 'The restored print title/filename does not match the saved interrupted job.'

    def _matches(self, printer):return self._identity_problem(printer) is None

    def _attempts(self):return integer(self.data.get('attempt_count'),0) or (1 if self.data.get('attempted') else 0)

    def _next_retry(self):
        last=number(self.data.get('last_attempt_at'),0)
        return last+self.config.retry_seconds if self.config and last is not None and self._attempts() else None

    def _refresh_ready(self,printer):
        if not self.refresh:return False
        meta=printer.get('report_meta',{})
        if meta.get('session')!=self.refresh['session']:return False
        fields={'gcode_state','mc_percent','layer_num','total_layer_num','hms','print_error'}|set(self._identity(printer))
        revisions=meta.get('field_revisions',{})
        return all(type(revisions.get(key)) is int and revisions[key]>self.refresh['revision'] for key in fields)

    def _refresh_for_retry(self,printer,now):
        meta=printer.get('report_meta',{})
        if self.refresh and self.refresh['session']!=meta.get('session'):self.refresh=None
        if self.refresh and self._refresh_ready(printer):return None
        if self.refresh and now-self.refresh['at']<15:
            return self._wait('refreshing','Refreshing printer status before considering another Resume. No Resume has been sent.')
        if now<self.next_refresh:return self._wait('refreshing','Waiting to refresh the printer connection; no Resume is being sent.')
        self.refresh={'ticket':uuid.uuid4().hex,'session':meta.get('session'),'revision':meta.get('revision',0),'at':now}
        self._reset_stable();self.phase='refreshing';self.message='Requesting fresh job, progress and error reports before the next recovery check.'
        return {'action':'refresh_status',**self.refresh}

    def refresh_result(self,request,error=None):
        with self.lock:
            if not self.refresh or request.get('ticket')!=self.refresh['ticket']:return
            if error:
                self.data['last_error']=str(error);self.refresh=None;self.next_refresh=time.monotonic()+15

    def _issue(self,printer,now,wall):
        count=self._attempts()+1
        self.data.update(attempted=True,attempt_count=count,last_attempt_at=wall,
                         resume_position=self._position(printer),resume_requested_at=wall,error=None)
        self._save();self.ticket=uuid.uuid4().hex;self.action_in_progress=True
        self.phase='resuming';self.message=f'Requesting standard firmware Resume, attempt {count} of {self.config.max_attempts}. The printer controls recovery.'
        return {'action':'resume','ticket':self.ticket,'outage':self.data['outage'],
                'session':printer.get('report_meta',{}).get('session'),'attempt':count,
                'refresh_ticket':self.refresh['ticket'] if self.refresh else None}

    @staticmethod
    def _temperatures(printer):
        ages=printer.get('report_meta',{}).get('field_ages',{})
        fresh=all(type(ages.get(key)) in {int,float} and 0<=ages[key]<THERMAL_MAX_AGE for key in THERMAL_FIELDS)
        return {'nozzle_temp':number(printer.get('nozzle_temp'),0,350),
                'nozzle_target':number(printer.get('nozzle_target'),0,300),
                'bed_temp':number(printer.get('bed_temp'),0,150),
                'bed_target':number(printer.get('bed_target'),0,100),'fresh':fresh}

    def _position(self,printer):
        raw=self._raw(printer)
        return {key:number(raw.get(field),0) for key,field in (
            ('line','mc_print_line_number'),('layer','layer_num'),('progress','mc_percent')) if self._fresh_fields(printer,field)}

    @staticmethod
    def _advanced(position,before):
        return any(type(value) in {int,float} and type(before.get(key)) in {int,float} and value>before[key]
                   for key,value in position.items())

    def _recovery_printing_stage(self,printer,wall):
        age=printer.get('report_meta',{}).get('field_ages',{}).get('stg_cur')
        requested=self.data.get('resume_requested_at')
        return bool(type(age) in {int,float} and 0<=age<30 and type(requested) in {int,float}
                    and age+.5<wall-requested and integer(self._raw(printer).get('stg_cur'),-1,255)==0)

    def _verify_running(self,printer,now,wall):
        """Read-only status after Resume. Firmware owns all recovery actions."""
        t=self._temperatures(printer);position=self._position(printer)
        printing=self._recovery_printing_stage(printer,wall)
        hot=bool(t['fresh'] and t['nozzle_temp'] is not None and t['nozzle_target'] is not None
                 and t['nozzle_target']>=170 and max(170,t['nozzle_target']-10)<=t['nozzle_temp']<=t['nozzle_target']+10
                 and t['bed_temp'] is not None and t['bed_target'] is not None
                 and (not t['bed_target'] or t['bed_target']-5<=t['bed_temp']<=t['bed_target']+10))
        baseline=self.data.get('resume_position',{})
        if hot and printing and self._advanced(position,baseline) and self._health_clear(printer):
            self.data={};self._save();self.ticket=None;self.action_in_progress=False
            return self._wait('resumed','Firmware recovery verified: heaters are ready and printing progress is advancing. No further resume command was sent.')
        self.data['error']=None
        stage=self._raw(printer).get('stg_cur')
        return self._wait('reheating' if not hot or stage in {2,7,15} else 'verifying',
            'Firmware recovery is underway. Waiting for reheating and verified printing progress; no further resume or heater commands are being sent.'
            if not hot else 'Heaters are ready. Waiting for fresh printing-stage and advancing progress reports to verify recovery.')

    def _bookmark(self, printer, wall):
        progress=number(printer.get('progress'),0,99);layer=integer(printer.get('layer'),1)
        total=integer(printer.get('total_layers'),2)
        identity=self._identity(printer)
        if (not self._fresh_fields(printer,'gcode_state','mc_percent','layer_num','total_layer_num')
                or progress is None or layer is None or total is None or layer>=total
                or not any(key in identity for key in ('subtask_name','gcode_file'))):return None
        temperatures=self._temperatures(printer)
        nozzle=temperatures['nozzle_target'];bed=temperatures['bed_target']
        verified=bool(temperatures['fresh'] and nozzle is not None and nozzle>=170 and bed is not None
                      and temperatures['nozzle_temp'] is not None and max(170,nozzle-5)<=temperatures['nozzle_temp']<=nozzle+10
                      and temperatures['bed_temp'] is not None and (not bed or bed-5<=temperatures['bed_temp']<=bed+10))
        return {'identity':identity,'filename':str(printer.get('filename','Interrupted print'))[:256],
                'progress':progress,'layer':layer,'total_layers':total,'seen_at':wall,
                'session':printer.get('report_meta',{}).get('session'),
                'heater_targets':{'nozzle':nozzle,'bed':bed} if verified else None}

    def _begin_interruption(self):
        if self.data.get('pending'):return
        self.data.update(pending=True,outage=uuid.uuid4().hex,prompt_session=None,attempted=False,attempt_count=0,error=None)
        self.refresh=None
        self.ticket=None;self._reset_stable();self._save()

    def _wait(self, phase, message, blockers=None):
        self.phase=phase;self.message=message;self._reset_stable()
        self.blockers=list(blockers if blockers is not None else [message] if phase in {'blocked','restoring','unconfirmed','attention','offline','expired'} else [])
        return None

    def _health_clear(self, printer):
        if not self._fresh_fields(printer,'hms','print_error'):return False
        health=printer.get('telemetry',{}).get('health',{})
        code=integer(self._raw(printer).get('print_error'),0)
        if code not in {0,POWER_LOSS_PROMPT}:return False
        # Only the exact power-loss prompt is exempted. Unstable voltage,
        # recovery failure, runout, user pause and all other faults stay blocked.
        if 'issues' in health:
            return not any(issue.get('severity')!='info' and not (
                issue.get('key')=='device_error:03008007')
                for issue in health['issues'])
        return not health.get('hms')

    def _readiness_problems(self, printer, other_fault):
        reasons=[]
        if not printer.get('fresh'):reasons.append('Printer status is unavailable or stale.')
        if printer.get('state')!='PAUSE':reasons.append('Waiting for the restored printer state to be PAUSE.')
        if other_fault:reasons.append('Another app fault, detection alert, bed-guard hold or printer action is active.')
        if printer.get('control',{}).get('blocked'):reasons.append(printer['control'].get('reason') or 'Printer controls are blocked.')
        identity=self._identity_problem(printer)
        if identity:reasons.append(identity)
        fields=('gcode_state','mc_percent','layer_num','total_layer_num')
        missing=[key for key in fields if not self._fresh_fields(printer,key)]
        labels={'gcode_state':'printer state','mc_percent':'progress','layer_num':'current layer','total_layer_num':'total layers'}
        if missing:reasons.append('Waiting for fresh restored '+', '.join(labels[key] for key in missing)+'.')
        if not self._fresh_fields(printer,'hms','print_error'):reasons.append('Waiting for fresh printer health and error reports.')
        elif not self._health_clear(printer):reasons.append('Another printer fault is active; only 0300-8007 is exempt from the recovery fault check.')
        old=self.data.get('bookmark',{});progress=number(printer.get('progress'),0,99)
        layer=integer(printer.get('layer'),1);total=integer(printer.get('total_layers'),2)
        if not old:return reasons or ['No saved interrupted job is available.']
        if progress is None or layer is None or total is None:reasons.append('Restored progress/layers are missing or still zero placeholders.')
        if total is not None and total!=old['total_layers']:reasons.append('Restored total layer count differs from the saved job.')
        if layer is not None and total is not None and layer>=total:reasons.append('The reported layer is already at or beyond the final layer.')
        # Recovery can roll back to a saved checkpoint, but zero/placeholder or
        # wildly different progress is not a restored progress bar.
        if progress is not None and not max(0,old['progress']-3)<=progress<=min(99,old['progress']+3):reasons.append('Restored percentage is outside the saved checkpoint range (3 percentage points).')
        if layer is not None and not max(1,old['layer']-5)<=layer<=old['layer']+5:reasons.append('Restored layer is outside the saved checkpoint range (5 layers).')
        if progress is not None and old['progress']>0 and progress<=0:reasons.append('The progress bar is still zero; nonzero saved progress must be restored first.')
        session=printer.get('report_meta',{}).get('session')
        if not session or self.data.get('prompt_session')!=session:reasons.append('Waiting for the power-loss prompt in the current printer connection.')
        try:power_loss_resume_body(printer)
        except ValueError as error:reasons.append(str(error))
        return reasons

    def _ready(self, printer, other_fault):return not self._readiness_problems(printer,other_fault)

    def observe(self, printer, *, other_fault=False, now=None, wall=None):
        now=time.monotonic() if now is None else now;wall=time.time() if wall is None else wall
        with self.lock:
            self.blockers=[];self.current_progress=number(printer.get('progress'),0,100)
            self.current_layer=integer(printer.get('layer'),0);self.current_total_layers=integer(printer.get('total_layers'),0)
            self.temperatures=self._temperatures(printer)
            if not self.config or not self.config.enabled:return self._wait('off','Power recovery auto-resume is off.')
            if self.data.get('manual_inhibit'):
                if printer.get('fresh') and printer.get('state') in {'PAUSE','IDLE','FINISH','FAILED'}:
                    self.data={};self._save()
                return self._wait('cancelled','Manual control cancelled automatic recovery. Waiting for the manual operation to settle; no Resume is being sent.')
            old=self.data.get('bookmark');meta=printer.get('report_meta',{})
            if old and wall-old['seen_at']>MAX_BOOKMARK_AGE:
                self.data={};self._save()
                return self._wait('expired','Interrupted-job memory expired after 24 hours. Resume manually after inspecting the print.')
            if not printer.get('fresh'):
                if old:self._begin_interruption()
                self.refresh=None
                return self._wait('offline' if old else 'waiting','Waiting for the printer to return; no resume command is being sent.' if old else 'Waiting for a fresh running print to remember.')
            state=printer.get('state')
            if old and old.get('session')!=meta.get('session'):self._begin_interruption()
            code=integer(self._raw(printer).get('print_error'),0)
            prompt=self._fresh_fields(printer,'print_error') and code==POWER_LOSS_PROMPT
            if old and prompt:self._begin_interruption()
            if self.data.get('pending') and old:
                if state=='RUNNING' and self._matches(printer):
                    if self.data.get('attempted'):
                        if not self.data.get('resume_accepted'):
                            self.data['resume_accepted']=True;self._save()
                        return self._verify_running(printer,now,wall)
                    self.data={};self._save();self.ticket=None;self.action_in_progress=False
                    return self._wait('running','The interrupted job is already running. No resume command is needed.')
                if state in {'FINISH','FAILED'} and self._fresh_fields(printer,'gcode_state') and (not prompt or self._attempts()):
                    self.data={};self._save();return self._wait('finished','The interrupted job ended. Automatic recovery was cancelled.')
                if self.action_in_progress:return self._wait('resuming','The current Resume attempt is in progress. Another request cannot overlap it.')
                if self.data.get('manual_required'):
                    return self._wait('blocked','Another printer fault or user pause was reported during recovery. Inspect the print and resume manually; automatic recovery for this interruption is inhibited.')
                if self.data.get('resume_accepted'):
                    return self._wait('blocked','The printer already accepted recovery and is now paused. Further action is manual; no additional Resume is being sent.')
                if prompt and self.data.get('prompt_session')!=meta.get('session'):
                    self.data['prompt_session']=meta.get('session');self._save()
                if not prompt and code not in {0,None} and self._fresh_fields(printer,'print_error'):
                    # In particular, never resume an explicitly user-paused job.
                    self.data['manual_required']=True;self._save()
                    return self._wait('blocked','A user pause or another printer error is active. Resolve it and resume manually if needed.')
                if self._fresh_fields(printer,'hms','print_error') and not self._health_clear(printer):
                    # HMS can briefly report toolhead/controller startup faults
                    # during a power restore. Do not resume while they are
                    # active, but do not turn them into a permanent user-pause
                    # latch either. Clearing HMS still requires the exact
                    # power-loss prompt, matching job, fresh health, retry
                    # delay and a new full stability window below.
                    self.refresh=None
                    return self._wait('blocked','A printer health fault is active. Waiting for the printer to report it cleared before rechecking power recovery.')
                count=self._attempts()
                if count:
                    if number(self.data.get('last_attempt_at'),0) is None:
                        self.data['last_attempt_at']=number(self.data.get('resume_requested_at'),0) or wall;self._save()
                    # A PAUSE with a freshly reported heating/checking stage is
                    # firmware activity, not evidence that another Resume is needed.
                    stage_age=meta.get('field_ages',{}).get('stg_cur')
                    busy_stage=(type(stage_age) in {int,float} and 0<=stage_age<30
                                and stage_age+.5<wall-self.data['last_attempt_at']
                                and integer(self._raw(printer).get('stg_cur')) in RECOVERY_BUSY_STAGES)
                    if state in {'PREPARE','SLICING'} or busy_stage:
                        self.refresh=None
                        return self._wait('reheating','The printer reports recovery/preparation activity. Waiting without sending another Resume.')
                    if state=='PAUSE' and self._fresh_fields(printer,'print_error') and code==0:
                        self.data['manual_required']=True;self._save()
                        return self._wait('blocked','The power-loss prompt has cleared but the job is paused. Automatic retries stopped; inspect it and resume manually if needed.')
                    if self.data.get('exhausted') and count>=self.config.max_attempts:
                        return self._wait('exhausted',self.data.get('error') or 'The Resume attempt limit was reached. Inspect and resume manually.')
                    if wall<self._next_retry():
                        return self._wait('retry_wait',f'Resume attempt {count} was made. Waiting before refreshing printer status; no request is being repeated yet.')
                    refresh=self._refresh_for_retry(printer,now)
                    if refresh is not None:return refresh
                    if not self._refresh_ready(printer):return None
                identity_problem=self._identity_problem(printer)
                if identity_problem:
                    if state=='RUNNING' and self._bookmark(printer,wall):
                        self.data={};self._save();return self._wait('changed','A different job is running. Recovery of the old job was cancelled.')
                    if count and identity_problem.startswith('The restored '):
                        self.data['manual_required']=True;self._save()
                        return self._wait('blocked',identity_problem+' Automatic retries stopped.')
                    return self._wait('restoring',identity_problem)
                if not self.data.get('prompt_session'):
                    return self._wait('unconfirmed','Connection restored. Waiting for Bambu’s power-loss recovery report; a network reconnect alone will not trigger resume.')
                problems=self._readiness_problems(printer,other_fault)
                if problems:
                    return self._wait('blocked' if other_fault or printer.get('control',{}).get('blocked') or not self._health_clear(printer) else 'restoring',
                                      problems[0],blockers=problems)
                if count>=self.config.max_attempts:
                    self.data['error']=f'Automatic recovery reached its limit of {self.config.max_attempts} Resume attempts. Fresh reports still show the job paused. Inspect and resume manually.'
                    self.data['exhausted']=True
                    self._save();return self._wait('exhausted',self.data['error'])
                session=meta.get('session');sample=meta.get('progress_revision')
                if self.stable_session!=session:
                    self._reset_stable();self.stable_session=session
                if self.stable_since is None:self.stable_since=now
                if sample is not None and sample!=self.last_sample:
                    self.stable_count+=1;self.last_sample=sample
                self.phase='stabilizing';self.message='Restored progress is available. Waiting for repeated consistent printer reports before the next Resume attempt.'
                if now-self.stable_since<self.config.stable_seconds or self.stable_count<self.config.stable_reports:return None
                # Persist before publish: a timeout or app restart must not spam
                # the printer with another copy of an uncertain resume request.
                return self._issue(printer,now,wall)
            if state=='RUNNING' and not other_fault:
                bookmark=self._bookmark(printer,wall)
                if bookmark:
                    previous=self.data.get('bookmark',{})
                    if (any(previous.get(key)!=value for key,value in bookmark.items() if key!='seen_at')
                            or wall-previous.get('seen_at',0)>=30):
                        self.data={'bookmark':bookmark};self._save()
                    self.phase='watching';self.message='Remembering this running job. If power fails, wait for the printer to restore its progress before one automatic resume.'
                    return None
            # A normal pause before the outage removes automatic eligibility.
            if state in {'PAUSE','FINISH','FAILED','IDLE'} and self.data:
                self.data={};self._save()
            if prompt:return self._wait('unconfirmed','Bambu reports an interrupted print, but no eligible running job was saved. Inspect the print and resume manually.')
            return self._wait('waiting','Waiting for a fresh running print. Manually paused jobs will not be automatically resumed.')

    def authorize(self, request, printer, *, other_fault=False):
        with self.lock:
            if request.get('action')!='resume':
                raise RuntimeError('Power recovery only supports the standard Resume action.')
            if (not self.config.enabled or request.get('ticket')!=self.ticket or request.get('outage')!=self.data.get('outage')
                    or request.get('session')!=printer.get('report_meta',{}).get('session') or not self._ready(printer,other_fault)
                    or request.get('attempt')!=self._attempts() or self._attempts()>self.config.max_attempts
                    or (self._attempts()>1 and (not self._refresh_ready(printer) or request.get('refresh_ticket')!=self.refresh['ticket']))):
                raise RuntimeError('Power-recovery resume withdrawn: the job, settings, connection, readiness or another guard changed.')

    def finish(self, request, outcome=None, error=None):
        with self.lock:
            if request.get('ticket')!=self.ticket:return
            self.action_in_progress=False;self.ticket=None
            self.refresh=None;self.data['error']=None
            if error or not outcome or not outcome.get('confirmed'):
                self.data['last_error']=str(error or (outcome or {}).get('message') or 'The Resume state was not confirmed.')[:600]
                self.phase='retry_wait';self.message='Resume was not confirmed. Waiting before a fresh printer-state check; no immediate retry is made.'
                self.blockers=[]
            else:
                self.data['resume_accepted']=True;self.data['last_error']=None
                self.phase='reheating';self.message='Printer accepted firmware recovery. Waiting for reheating and advancing print progress.'
                self.blockers=[]
            self._save()

    def cancel(self,*,inhibit=False):
        with self.lock:
            self.data={'manual_inhibit':True} if inhibit else {};self.ticket=None;self.action_in_progress=False;self._reset_stable();self._save()
            self.refresh=None
            self.blockers=[]
            self.phase='cancelled';self.message='Automatic recovery for this interruption was cancelled. Resume manually when ready.'

    def protecting_interrupted_job(self):
        with self.lock:return bool(self.config and self.config.enabled and self.data.get('pending') and self.data.get('bookmark'))

    def snapshot(self):
        with self.lock:
            bookmark=self.data.get('bookmark',{})
            return {'enabled':bool(self.config and self.config.enabled),'phase':self.phase,'message':self.message,
                    'pending':bool(self.data.get('pending')),'filename':bookmark.get('filename'),
                    'saved_progress':bookmark.get('progress'),'saved_layer':bookmark.get('layer'),
                    'power_loss_confirmed':bool(self.data.get('prompt_session')),'stable_reports':self.stable_count,
                    'stable_seconds':round(time.monotonic()-self.stable_since,1) if self.stable_since is not None else 0,
                    'current_progress':self.current_progress,'current_layer':self.current_layer,'current_total_layers':self.current_total_layers,
                    'temperatures':dict(self.temperatures),'saved_heater_targets':bookmark.get('heater_targets'),
                    'resume_method':'bambu_studio_hms',
                    'attempt_count':self._attempts(),'max_attempts':self.config.max_attempts if self.config else 3,
                    'retry_seconds':self.config.retry_seconds if self.config else 180,
                    'next_retry_at':self._next_retry() if self.data.get('pending') and self.phase in {'retry_wait','refreshing','stabilizing'} else None,
                    'last_error':self.data.get('last_error'),
                    'blockers':list(self.blockers),
                    'attempted':bool(self.data.get('attempted')),'action_in_progress':self.action_in_progress,'error':self.data.get('error')}

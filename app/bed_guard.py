"""Previous-print interlock and local empty-bed comparison. No cloud inference."""
from __future__ import annotations
import hashlib
import json
import threading
import time
import uuid
from pathlib import Path

import cv2
import numpy as np
from PIL import Image
from app.print_files import atomic_json

IDLE={'IDLE','FINISH','FAILED'}
ACTIVE={'PREPARE','SLICING','RUNNING','PAUSE'}
# Known preparation stages only. P1S stage 13 (homing) can remain reported
# through its nozzle load line, so layer 0 / progress 0 alone is not sufficient.
PRE_DEPOSITION_STAGES={1,2,3,7,9,11,14,15,18,25,31,36,37,38,54}


def crop_bed(image,roi):
    width,height=image.size
    box=(round(roi[0]*width),round(roi[1]*height),round(roi[2]*width),round(roi[3]*height))
    part=image.convert('RGB').crop(box)
    if min(part.size)<64:raise ValueError('The selected bed region is too small. Include the full build surface.')
    part.thumbnail((640,480))
    return np.asarray(part)


def compare_bed(reference,current,threshold):
    """Register the bed plane, then measure robust photometric differences.

    Low texture, large pose changes, insufficient overlap and obscured views
    produce UNKNOWN, never a clear result suitable for automatic resume.
    """
    unknown=lambda message:{'state':'unknown','message':message,'difference_percent':None,'alignment_inliers':0}
    if reference.shape!=current.shape:return unknown('Camera dimensions changed. Capture a new empty-bed reference.')
    ref=cv2.cvtColor(reference,cv2.COLOR_RGB2GRAY);now=cv2.cvtColor(current,cv2.COLOR_RGB2GRAY)
    if np.std(ref)<7 or np.std(now)<7:return unknown('The bed view has too little detail or lighting for a reliable comparison.')
    orb=cv2.ORB_create(nfeatures=1800,edgeThreshold=16,fastThreshold=12)
    kr,dr=orb.detectAndCompute(ref,None);kn,dn=orb.detectAndCompute(now,None)
    if dr is None or dn is None:return unknown('The camera cannot align the bed surface. Clear it manually and check the view.')
    pairs=cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(dn,dr,k=2)
    good=[a for pair in pairs if len(pair)==2 for a,b in [pair] if a.distance<.7*b.distance and a.distance<55]
    if len(good)<24:return unknown('Not enough matching bed detail. The part, nozzle, lighting or bed position may obstruct the view.')
    src=np.float32([kn[m.queryIdx].pt for m in good]);dst=np.float32([kr[m.trainIdx].pt for m in good])
    transform,inliers=cv2.findHomography(src,dst,cv2.RANSAC,2.5)
    if transform is None or inliers is None or not np.isfinite(transform).all():return unknown('The bed view could not be aligned.')
    keep=inliers.ravel().astype(bool);count=int(keep.sum());height,width=ref.shape
    if count<20 or count/len(good)<.65:return unknown('Bed alignment is uncertain. Automatic clear confirmation is blocked.')
    area=cv2.contourArea(cv2.convexHull(dst[keep]))/(width*height)
    if area<.25:return unknown('Visible matching detail covers too little of the bed to confirm it clear.')
    corners=np.float32([[0,0],[width,0],[width,height],[0,height]]).reshape(1,4,2)
    mapped=cv2.perspectiveTransform(corners,transform)[0]
    if not np.isfinite(mapped).all() or np.max(np.linalg.norm(mapped-corners[0],axis=1))>min(width,height)*.18:
        return unknown('Bed/camera position differs too much from the reference. Match the starting-bed view before automatic checks.')
    aligned=cv2.warpPerspective(current,transform,(width,height))
    overlap=cv2.warpPerspective(np.ones(now.shape,np.uint8),transform,(width,height),flags=cv2.INTER_NEAREST)
    margin=max(4,round(min(width,height)*.02));overlap[:margin]=0;overlap[-margin:]=0;overlap[:,:margin]=0;overlap[:,-margin:]=0
    valid=overlap.astype(bool)
    if valid.sum()<width*height*.8:return unknown('Too much of the bed is hidden or outside the reference view.')
    a=cv2.GaussianBlur(reference.astype(np.float32),(7,7),0)
    b=cv2.GaussianBlur(aligned.astype(np.float32),(7,7),0)
    # Compensate only a small uniform light shift; large changes are unknown.
    offset=np.median(b[valid]-a[valid],axis=0)
    if np.max(np.abs(offset))>30:return unknown('Lighting changed too much. Restore lighting or capture a new empty-bed reference.')
    difference=np.max(np.abs(b-a-offset),axis=2)
    mask=((difference>26)&valid).astype(np.uint8)
    mask=cv2.morphologyEx(mask,cv2.MORPH_OPEN,np.ones((3,3),np.uint8))
    fraction=float(mask.sum()/max(1,valid.sum())*100)
    _,_,components,_=cv2.connectedComponentsWithStats(mask,8)
    largest=float(components[1:,cv2.CC_STAT_AREA].max()/max(1,valid.sum())*100) if len(components)>1 else 0
    state='clear' if fraction<=min(.15,threshold*.1) and largest<.08 else 'occupied' if fraction>=threshold or largest>=max(.2,threshold*.15) else 'unknown'
    return {'state':state,'difference_percent':round(fraction,2),'alignment_inliers':count,
            'message':{'clear':'Bed view matches the empty reference.','occupied':'Something differs from the empty-bed reference. Inspect for a remaining part, tool, hand or obstruction.',
                       'unknown':'The comparison is inconclusive; automatic clear confirmation is blocked.'}[state]}


class BedGuard:
    def __init__(self,directory):
        self.root=Path(directory);self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.lock=threading.RLock();self.stop_event=threading.Event();self.worker=None
        self.scope=None;self.path=None;self.reference=None;self.data={};self.config=None
        self.visual={'state':'unknown','message':'Capture an empty-bed reference to enable visual checking.','difference_percent':None}
        self.last_sequence=None;self.checked_at=0;self.clear_start=None;self.clear_count=0;self.clear_at=0
        self.ticket=None;self.owned_pause=False;self.pause_at=0;self.warning=None;self.action_in_progress=False
        self.start_clear_at=0;self.check_state='idle'

    def launch(self,callback):
        if self.worker and self.worker.is_alive():return
        def loop():
            while not self.stop_event.is_set():
                try:callback();self.warning=None
                except Exception:self.warning='Bed-clear guard needs attention. Check its status and inspect the build plate.'
                self.stop_event.wait(1)
        self.worker=threading.Thread(target=loop,name='printwatch-bed-guard',daemon=True);self.worker.start()

    def context(self,serial,fingerprint,config):
        scope=hashlib.sha256((serial+'|'+fingerprint+'|'+json.dumps(config.roi)).encode()).hexdigest()[:32]
        with self.lock:
            was_enabled=bool(self.config and self.config.enabled)
            self.config=config.model_copy(deep=True)
            if self.scope==scope:
                if not config.enabled:
                    self.start_clear_at=0;self.check_state='idle';self._reset_clear()
                elif config.resume_mode!='auto' and self.check_state=='verifying_clear':
                    self.check_state='blocked';self._reset_clear()
                if config.enabled and not was_enabled and self.data.get('last_state') in IDLE|{None}:
                    self.data.update(requires_clear=True,manual_clear_at=0);self._save()
                return
            self.scope=scope;self.path=self.root/(scope+'.json');self.reference=None
            self.data={'requires_clear':bool(config.enabled),'previous_print':None,'last_state':None,'signature':None,'job':None,'generation':0,
                       'pause_attempted':None,'resume_attempted':None,'hold_job':None,'manual_clear_at':0,'reference_at':None,'job_id':None}
            if self.path.exists():
                try:self.data.update(json.loads(self.path.read_text()))
                except (ValueError,OSError):pass
            ref=self.root/(scope+'.png')
            if ref.exists():
                try:
                    with Image.open(ref) as image:self.reference=np.asarray(image.convert('RGB')).copy()
                except (ValueError,OSError):pass
            self.last_sequence=None;self.checked_at=0;self.clear_at=0;self.clear_start=None;self.clear_count=0
            self.ticket=None;self.owned_pause=False;self.pause_at=0;self.action_in_progress=False
            self.start_clear_at=0;self.check_state='idle'
            self.visual={'state':'unknown','message':'Waiting for a fresh bed comparison.' if self.reference is not None else 'No empty-bed reference for this printer/camera view.','difference_percent':None}

    def _save(self):
        if self.path:atomic_json(self.path,self.data)

    def calibrate(self,image,printer,confirm):
        with self.lock:
            if not printer.get('fresh') or printer.get('state') not in IDLE:raise ValueError('Capture the reference only while the printer is idle or finished, after removing every part.')
            if confirm!='BED IS EMPTY':raise ValueError('Confirm that the full bed is empty before saving its reference.')
            reference=crop_bed(image,self.config.roi)
            check=compare_bed(reference,reference,self.config.difference_percent)
            if check['state']!='clear':raise ValueError(check['message'])
            target=self.root/(self.scope+'.png');temporary=target.with_suffix('.tmp')
            Image.fromarray(reference).save(temporary,format='PNG');temporary.chmod(0o600);temporary.replace(target)
            self.reference=reference;self.data.update(reference_at=time.time(),requires_clear=False,hold_job=None,manual_clear_at=time.time(),last_state=printer.get('state'),action_error=None)
            self.ticket=None;self.owned_pause=False;self.action_in_progress=False;self.clear_at=0;self.clear_start=None;self.clear_count=0;self.visual=check
            self.check_state='idle';self.start_clear_at=0;self._save()

    @staticmethod
    def before_deposition(printer):
        state=printer.get('state')
        if state in {'PREPARE','SLICING'}:return True
        if state!='RUNNING':return False
        layer=printer.get('layer') if printer.get('layer_fresh') else None
        progress=printer.get('progress')
        if isinstance(layer,(int,float)) and layer>=1:return False
        if isinstance(progress,(int,float)) and progress>0:return False
        telemetry=printer.get('telemetry',{})
        stage=telemetry.get('reported',{}).get('stg_cur',telemetry.get('stage',{}).get('id'))
        age=printer.get('report_meta',{}).get('field_ages',{}).get('stg_cur')
        return type(stage) is int and stage in PRE_DEPOSITION_STAGES and (age is None or age<5)

    def _new_job(self,printer):
        last=self.data.get('last_state');state=printer.get('state')
        return state in ACTIVE and (last not in ACTIVE or (state in {'PREPARE','SLICING'} and last in {'RUNNING','PAUSE'}))

    def _start_cleared(self,now):
        return bool(not self.data.get('requires_clear') and (
            self.start_clear_at and 0<=now-self.start_clear_at<5 or
            self.data.get('manual_clear_at') and 0<=time.time()-self.data['manual_clear_at']<60))

    def needs_frame(self,printer,*,recovering=False):
        """No camera reads at idle, after completion, or during normal printing."""
        with self.lock:
            if recovering or not self.config or not self.config.enabled or not printer.get('fresh'):return False
            if printer.get('state')=='PAUSE' and self.owned_pause and self.config.resume_mode=='auto':
                return bool(self.reference is not None and not self.action_in_progress and self.data.get('resume_attempted')!=self.data.get('job'))
            return bool(self.reference is not None and self._new_job(printer) and self.before_deposition(printer)
                        and not self._start_cleared(time.monotonic()))

    def needs_start_frame(self):
        with self.lock:
            return bool(self.config and self.config.enabled and self.reference is not None and not self._start_cleared(time.monotonic()))

    def _check_start_view(self,image,sequence,captured,now,monitoring):
        self.check_state='checking';self.start_clear_at=0;self._reset_clear()
        if self.reference is None:
            self.visual={'state':'unknown','message':'Capture an empty-bed reference or manually confirm the bed clear before starting.','difference_percent':None}
        elif not monitoring or image is None or not captured or not 0<=now-captured<5:
            self.visual={'state':'unknown','message':'No fresh start-of-print frame. Inspect and confirm the bed clear before starting.','difference_percent':None}
        else:
            self.last_sequence=sequence;self.checked_at=now
            try:self.visual=compare_bed(self.reference,crop_bed(image,self.config.roi),self.config.difference_percent)
            except (ValueError,cv2.error):
                self.visual={'state':'unknown','message':'The start-of-print camera view cannot be compared. Inspect and confirm the bed clear.','difference_percent':None}
        clear=self.visual['state']=='clear'
        self.check_state='passed' if clear else 'blocked'
        self.data.update(requires_clear=not clear,manual_clear_at=0)
        if clear:self.start_clear_at=now

    def check_start(self,printer,*,image=None,sequence=None,captured=0,monitoring=False,now=None):
        """One explicit preflight, immediately before a local print is dispatched."""
        now=time.monotonic() if now is None else now
        with self.lock:
            if not self.config or not self.config.enabled:return
            if not printer.get('fresh') or printer.get('state') not in IDLE:raise ValueError('Bed-clear guard: wait for a fresh idle printer before starting a new job.')
            if not self._start_cleared(now):
                self._check_start_view(image,sequence,captured,now,monitoring);self._save()
            else:self.check_state='passed'
            self.require_start_clear()

    def observe(self,printer,*,image=None,sequence=None,captured=0,now=None,monitoring=False,other_fault=False,recovering=False):
        now=time.monotonic() if now is None else now
        with self.lock:
            # An interrupted model must stay on its plate. Transient boot-time
            # IDLE/PREPARE reports are not a completed part or a new print job.
            if recovering:self._reset_clear();return None
            if not self.config or not printer.get('fresh'):self._reset_clear();return None
            state=printer.get('state');last=self.data.get('last_state');raw=printer.get('telemetry',{}).get('reported',{})
            signature=json.dumps([printer.get('filename'),raw.get('task_id'),raw.get('subtask_id'),raw.get('gcode_file')])
            job_id=tuple(str(raw.get(k)) for k in ['task_id','subtask_id'] if raw.get(k) not in {None,'',0,'0'}) or None
            previous_id=self.data.get('job_id')
            changed=False
            # Plate paths and titles arrive as changing metadata, not new jobs.
            new_job=self._new_job(printer)
            if state in ACTIVE and new_job:
                self.data['generation']+=1;self.data['job']=str(self.data['generation'])+':'+hashlib.sha256(signature.encode()).hexdigest()[:16]
                self.data['signature']=signature;self.owned_pause=False;self.ticket=None;self.action_in_progress=False;self.data['action_error']=None
                self.data['hold_job']=None
                if not self.config.enabled:self.check_state='idle'
                elif self._start_cleared(now):self.check_state='passed'
                elif not self.before_deposition(printer):self.check_state='skipped'
                else:
                    self._check_start_view(image,sequence,captured,now,monitoring)
                    if self.data['requires_clear']:self.data['hold_job']=self.data['job']
                # A passed preflight is consumed by this job, never reused for another.
                self.start_clear_at=0;self.data['manual_clear_at']=0
                self._reset_clear();changed=True
            if job_id and job_id!=previous_id:self.data['job_id']=job_id;changed=True
            job=self.data.get('job')
            if (state=='RUNNING' and self.data.get('hold_job')==job and job and self.data.get('pause_attempted')==job
                    and not self.action_in_progress and (self.owned_pause or last=='PAUSE')):
                # A physical-panel/Handy resume is a manual override too. Do
                # not fight it with another pause or suppress failure protection.
                self.data.update(requires_clear=False,hold_job=None,manual_clear_at=0)
                self.owned_pause=False;self.ticket=None;self.check_state='passed';changed=True
            if state in IDLE and (last in ACTIVE or (state=='FINISH' and last!='FINISH')):
                self.data.update(requires_clear=True,previous_print=printer.get('filename'),hold_job=None,manual_clear_at=0)
                self.owned_pause=False;self.ticket=None;self._reset_clear();self.start_clear_at=0;self.check_state='idle';changed=True
            if state!=last:self.data['last_state']=state;changed=True
            if changed:self._save()
            fresh=bool(monitoring and image is not None and captured and 0<=now-captured<5)
            # The only repeated comparison is an explicitly enabled auto-resume
            # check while this guard's own pause is still holding the new job.
            compare_allowed=bool(self.config.enabled and state=='PAUSE' and self.owned_pause and self.config.resume_mode=='auto'
                                 and self.data.get('resume_attempted')!=self.data.get('job') and not self.action_in_progress)
            if fresh and compare_allowed and sequence!=self.last_sequence and self.reference is not None:
                self.check_state='verifying_clear'
                self.last_sequence=sequence;self.checked_at=now
                self.visual=compare_bed(self.reference,crop_bed(image,self.config.roi),self.config.difference_percent)
                if self.visual['state']=='clear':
                    if self.clear_start is None:self.clear_start=now
                    self.clear_count+=1
                    if self.clear_count>=self.config.clear_frames and now-self.clear_start>=self.config.clear_seconds:
                        self.clear_at=now
                else:
                    self._reset_clear()
            elif not fresh or not compare_allowed:self._reset_clear()
            job=self.data.get('job');held=self.data.get('hold_job')==job and job is not None
            ready=bool(self.config.enabled and monitoring and not printer.get('control',{}).get('blocked') and not self.action_in_progress)
            if held and ready and state=='RUNNING' and self.data.get('pause_attempted')!=job:
                # A first observation late in an existing print cannot establish
                # that this was a new-job obstruction. Do not pause retrospectively.
                if not self.before_deposition(printer):
                    self.data['hold_job']=None;self.check_state='skipped';self._save();return None
                self.data['pause_attempted']=job;self.data['manual_clear_at']=0;self._save()
                self.ticket=uuid.uuid4().hex;self.action_in_progress=True
                return {'action':'pause','ticket':self.ticket,'job':job}
            clear=self.clear_at and now-self.clear_at<3 and self.visual['state']=='clear'
            if (held and ready and self.owned_pause and state=='PAUSE' and clear and captured>self.pause_at
                    and self.config.resume_mode=='auto' and not other_fault and self.data.get('resume_attempted')!=job):
                self.data['resume_attempted']=job;self._save();self.ticket=uuid.uuid4().hex;self.action_in_progress=True
                return {'action':'resume','ticket':self.ticket,'job':job}
            return None

    def _reset_clear(self):self.clear_count=0;self.clear_start=None;self.clear_at=0

    def authorize(self,request,printer,*,now=None,other_fault=False):
        now=time.monotonic() if now is None else now
        with self.lock:
            if not self.config.enabled or request['ticket']!=self.ticket or request['job']!=self.data.get('job') or self.data.get('hold_job')!=request['job']:
                raise RuntimeError('Pending bed-clear action was withdrawn because settings or the print changed.')
            if not printer.get('fresh'):raise RuntimeError('Bed-clear action withdrawn: printer status is stale.')
            if request['action']=='pause' and not self.before_deposition(printer):raise RuntimeError('Bed-clear pause withdrawn: the pre-print preparation window has ended.')
            if request['action']=='resume' and (not self.owned_pause or self.config.resume_mode!='auto' or other_fault or not self.clear_at or now-self.clear_at>=3 or self.visual['state']!='clear'):
                raise RuntimeError('Automatic resume withdrawn: the bed is not freshly verified clear or another fault is active.')

    def finish(self,request,outcome=None,error=None):
        with self.lock:
            if request['ticket']!=self.ticket:return
            self.action_in_progress=False
            if error:
                self.data['action_error']=str(error);self.check_state='blocked'
            elif request['action']=='pause':
                self.owned_pause=bool(outcome.get('confirmed'));self.pause_at=time.monotonic();self._reset_clear()
                self.data['action_error']=None;self.check_state='blocked'
            else:
                self.data.update(requires_clear=False,hold_job=None,action_error=None,manual_clear_at=0);self.owned_pause=False;self.check_state='passed'
            self.ticket=None;self._save()

    def manual_clear(self,printer,confirm):
        with self.lock:
            if confirm!='BED IS EMPTY':raise ValueError('Confirm that you inspected the full bed and removed the previous print.')
            if not printer.get('fresh') or printer.get('state') not in IDLE|{'PAUSE'}:raise ValueError('Pause the printer or wait until it is idle before confirming the bed clear.')
            self.data.update(requires_clear=False,hold_job=None,manual_clear_at=time.time(),action_error=None,last_state=printer.get('state'))
            self.owned_pause=False;self.ticket=None;self.action_in_progress=False;self._reset_clear();self.start_clear_at=0;self.check_state='idle';self._save()

    def require_start_clear(self):
        with self.lock:
            if not self.config or not self.config.enabled:return
            if not self._start_cleared(time.monotonic()):
                raise ValueError('Bed-clear guard: the start check could not confirm an empty bed. Inspect and remove the previous part, then Confirm bed is clear or retry the start with a fresh empty-bed view.')

    def holding(self):
        with self.lock:return bool(self.config and self.config.enabled and self.data.get('hold_job') and self.data.get('hold_job')==self.data.get('job'))

    def confirmation_identity(self):
        with self.lock:return (self.scope,self.data.get('job'),self.holding())

    def snapshot(self):
        with self.lock:
            return {'enabled':bool(self.config and self.config.enabled),'resume_mode':self.config.resume_mode if self.config else 'manual',
                    'check_state':self.check_state,'checking':self.check_state in {'checking','verifying_clear'},
                    'check_id':self.data.get('job'),
                    'reference_ready':self.reference is not None,'reference_at':self.data.get('reference_at'),
                    'requires_clear':bool(self.data.get('requires_clear')),'previous_print':self.data.get('previous_print'),
                    'holding':self.holding(),'pause_attempted':bool(self.data.get('job') and self.data.get('pause_attempted')==self.data.get('job')),
                    'resume_attempted':bool(self.data.get('job') and self.data.get('resume_attempted')==self.data.get('job')),
                    'pause_confirmed':self.owned_pause,'action_error':self.data.get('action_error'),'action_in_progress':self.action_in_progress,
                    'visual':dict(self.visual),'clear_frames':self.clear_count,'clear_seconds':round(time.monotonic()-self.clear_start,1) if self.clear_start is not None else 0,
                    'check_age_seconds':round(time.monotonic()-self.checked_at,1) if self.checked_at else None,'warning':self.warning}

    def close(self):
        self.stop_event.set()
        with self.lock:self.ticket=None;self.owned_pause=False
        if self.worker:self.worker.join(timeout=20)

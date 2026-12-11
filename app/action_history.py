"""Allowlisted action evidence for local logs. Never raw MQTT or settings."""
from copy import deepcopy
import uuid

from app.telemetry import integer


def context(monitor,source,action,reason,*,printer=None,evidence=None,outcome='triggered',trigger_id=None):
    printer=printer if printer is not None else monitor.printer.snapshot()
    stage=printer.get('telemetry',{}).get('stage',{})
    health=printer.get('telemetry',{}).get('health',{})
    meta=printer.get('report_meta',{})
    return {'history':{'version':1,'trigger_id':trigger_id or uuid.uuid4().hex,'source':source,'action':action,
        'outcome':outcome,'reason':reason,
        'print':{key:printer.get(key) for key in ['filename','state','progress','layer','total_layers','fresh','layer_fresh','nozzle_temp','nozzle_target','bed_temp','bed_target']},
        'temperature_field_ages':{key:printer.get('report_meta',{}).get('field_ages',{}).get(key)
                                  for key in ['nozzle_temper','nozzle_target_temper','bed_temper','bed_target_temper']},
        'printer_health':{'print_error':integer(health.get('print_error'),0,0xFFFFFFFF),
            'hms':[{key:integer(item.get(key),0,0xFFFFFFFF) for key in ('attr','code')}
                   for item in health.get('hms',[])[:100] if isinstance(item,dict)],
            'session':meta.get('session'),
            'field_ages':{key:meta.get('field_ages',{}).get(key) for key in ('hms','print_error')},
            'field_revisions':{key:meta.get('field_revisions',{}).get(key) for key in ('hms','print_error')}},
        'stage':{key:stage.get(key) for key in ['id','name']},
        'monitoring':{'running':monitor.running,'armed':monitor.armed},'evidence':deepcopy(evidence or {})}}


def result(payload,outcome,*,message=None,confirmed=None):
    next=deepcopy(payload);entry=next['history'];entry['outcome']=outcome
    entry['result']={'message':message,'confirmed':confirmed}
    return next


def detection_evidence(decision,detections,settings,captured,now):
    candidates=[d for d in detections if d.get('class')==decision.get('class') and d.get('pause_eligible',True)]
    best=max(candidates,key=lambda d:d.get('pause_confidence',d.get('confidence',0)),default={})
    return {'failure_class':decision.get('class'),'confidence':best.get('pause_confidence',best.get('confidence')),
        'threshold':settings.pause_confidence,'frames':decision.get('streak'),'required_frames':settings.consecutive_frames,
        'duration_seconds':decision.get('duration_seconds'),'minimum_seconds':settings.minimum_seconds,
        'first_layer_guard':settings.first_layer_guard,'stage':settings.stage,'engine':settings.engine,
        'frame_age_seconds':round(max(0,now-captured),2),'warmup_seconds':settings.warmup_seconds}


def bed_evidence(snapshot,config):
    visual=snapshot.get('visual',{})
    return {'check_state':snapshot.get('check_state'),'visual_state':visual.get('state'),
        'visual_message':visual.get('message'),'difference_percent':visual.get('difference_percent'),
        'difference_threshold':config.difference_percent,'clear_frames':snapshot.get('clear_frames'),
        'required_clear_frames':config.clear_frames,'clear_seconds':snapshot.get('clear_seconds'),
        'required_clear_seconds':config.clear_seconds,'resume_mode':config.resume_mode}

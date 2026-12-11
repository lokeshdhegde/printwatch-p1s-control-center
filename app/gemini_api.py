"""Gemini routes and bridge to the same handlers used by dashboard controls."""
import asyncio
import time
import uuid
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.gemini import ChatInput, GeminiSettings, redact
from app.lan_controls import DeviceControl
from app.printer_api import device_control, send_file, start_print, StartPrint
from app.config import DetectionConfig, BedGuardConfig, PowerRecoveryConfig

router=APIRouter(prefix='/api/gemini')


class ConfirmAction(BaseModel):
    model_config=ConfigDict(extra='forbid')
    confirmation_id:str=Field(pattern=r'^[a-f0-9]{32}$')


class PrinterCommand(BaseModel):
    model_config=ConfigDict(extra='forbid')
    action:str=Field(pattern=r'^(pause|resume|stop|light_on|light_off)$')


class AutoArmValue(BaseModel):
    model_config=ConfigDict(extra='forbid')
    enabled:bool


class MonitorControl(BaseModel):
    model_config=ConfigDict(extra='forbid')
    action:Literal['start','stop','arm','disarm','reset']


class ConnectionControl(BaseModel):
    model_config=ConfigDict(extra='forbid')
    action:Literal['connect','discover_camera']


class DetectionUpdate(BaseModel):
    model_config=ConfigDict(extra='forbid')
    engine:Literal['ensemble','yolo']|None=None
    tiled:bool|None=None
    require_agreement:bool|None=None
    first_layer_guard:bool|None=None
    confidence:float|None=None
    pause_confidence:float|None=None
    obico_confidence:float|None=None
    consecutive_frames:int|None=None
    minimum_seconds:float|None=None
    interval_seconds:float|None=None
    warmup_seconds:float|None=None
    pause_classes:list[Literal['spaghetti','stringing','zits']]|None=None
    image_size:Literal[320,416,640]|None=None
    device:Literal['cpu','mps']|None=None
    roi:list[float]|None=None


class BedGuardOptions(BaseModel):
    model_config=ConfigDict(extra='forbid')
    enabled:bool|None=None
    resume_mode:Literal['manual','auto']|None=None


class LightingPreference(BaseModel):
    model_config=ConfigDict(extra='forbid')
    enabled:bool=Field(strict=True)


class RecoveryPreference(LightingPreference):
    stable_seconds:float|None=None
    stable_reports:int|None=None
    retry_seconds:float|None=None
    max_attempts:int|None=None


class SendFile(BaseModel):
    model_config=ConfigDict(extra='forbid')
    file_id:str=Field(pattern=r'^[a-f0-9]{32}$')


class StartFile(StartPrint):
    file_id:str=Field(pattern=r'^[a-f0-9]{32}$')


def job_identity(monitor):
    printer=monitor.printer.snapshot()
    raw=printer.get('telemetry',{}).get('reported',{})
    return (monitor.settings.printer.serial,monitor.settings.printer.host,printer.get('filename'),printer.get('state'),raw.get('task_id'),raw.get('subtask_id'),monitor.bed_guard.confirmation_identity())


def confirmation(monitor,tool,args,label,description):
    identity=uuid.uuid4().hex
    monitor.gemini.pending.clear()
    monitor.gemini.pending[identity]={'tool':tool,'args':args,'expires':time.monotonic()+600,'job':job_identity(monitor)}
    return {'confirmation_required':True,'confirmation_id':identity,'label':label,'description':description,
            'message':'Waiting for your confirmation in the chat card. No command has been sent.'}


def explicit_device_control(args):
    """Never let omitted model arguments become physical default settings."""
    action=args.get('action')
    if not isinstance(action,str):raise ValueError('Specify an explicit supported device action. No command was sent.')
    required={'value'} if action in {'nozzle','bed','fan','speed','jog','extrude','nozzle_hardware'} else set()
    required|={
        'fan':{'fan'},'jog':{'axis'},'load':{'unit','slot','temperature'},'unload':{'temperature'},
        'rfid':{'unit','slot'},'filament':{'unit','slot','material','color','preset','nozzle_min','nozzle_max'},
        'ams_options':{'unit','startup_read','insert_read','remaining'},'nozzle_hardware':{'nozzle_type'},
        'recording':{'enabled'},'timelapse':{'enabled'},'ams_auto_refill':{'enabled'},
    }.get(action,set())
    if action in {'nozzle','bed'} and 'temperature' in args:
        raise ValueError('For nozzle or bed target temperature, use value in degrees Celsius; temperature is only for AMS load/unload. No command was sent.')
    missing=sorted(required-set(args))
    if missing:raise ValueError('Specify explicit '+', '.join(missing)+' for '+str(action)+'. No default setting was applied and no command was sent.')
    if 'value' in required and type(args['value']) not in {int,float}:
        raise ValueError('Use a numeric value for '+action+'. No command was sent.')
    return DeviceControl.model_validate(args)


async def invoke(request,name,args,confirmed=False):
    monitor=request.app.state.monitor
    if not monitor.gemini.allow_controls:raise ValueError('Printer controls are disabled in Gemini settings.')
    # Imports are deferred to avoid a main -> router -> main cycle.
    from app.main import command, PrinterAction, monitor_action, connect, camera_discover, settings
    if name=='monitor_control':
        values=MonitorControl.model_validate(args)
        if values.action=='disarm' and monitor.settings.detection.auto_arm:
            await asyncio.to_thread(monitor.configure_auto_arm,False)
            state=monitor.snapshot()
        else:state=await monitor_action(request,values.action)
        messages={'start':'Monitoring is running using the saved camera. Camera and analysis freshness are shown in the dashboard.',
                  'stop':'Monitoring stopped and auto-pause disarmed. No physical print command was sent.',
                  'arm':'Auto-pause armed. The saved warm-up and detection rules apply.',
                  'disarm':'Auto-pause disarmed. Always auto-arm is off; it will not immediately re-arm.',
                  'reset':'Alert acknowledged. Automatic arming resumes when ready.' if monitor.settings.detection.auto_arm else 'Alert acknowledged. Auto-pause stays disarmed.'}
        result={'message':messages[values.action],'monitor':state['monitor'],'camera':state['camera'],
                'always_auto_arm':monitor.settings.detection.auto_arm}
        if values.action=='start' and monitor.settings.camera.kind=='browser':
            result['dashboard_camera']='start_browser'
            result['message']='Monitoring started on the server. The chat page is completing browser-camera access; permission and a fresh frame are still required.'
        return result
    if name=='connection_control':
        values=ConnectionControl.model_validate(args)
        await (connect(request) if values.action=='connect' else camera_discover(request))
        # Both underlying endpoints can return settings with connection values.
        # Return only the public operational outcome to the assistant.
        state=monitor.printer.snapshot()
        return {'message':'Saved printer connection requested.' if values.action=='connect' else 'Selected printer discovered; its IP was saved locally.',
                'connected':state.get('connected'),'fresh':state.get('fresh'),'state':state.get('state')}
    if name=='update_detection_settings':
        values=DetectionUpdate.model_validate(args)
        patch=values.model_dump(exclude_unset=True)
        if not patch:raise ValueError('Specify at least one detection setting to change.')
        DetectionConfig.model_validate({**monitor.settings.detection.model_dump(),**patch})
        saved=await settings(request,{'detection':patch})
        return {'message':'Requested detection settings saved. Monitoring was not started or stopped automatically.','detection':saved['detection']}
    if name=='set_learning_capture':
        from app.learning_api import settings as learning_settings
        values=AutoArmValue.model_validate(args)
        learning=monitor.settings.learning.model_copy(update={'enabled':values.enabled})
        await learning_settings(request,learning)
        return {'message':'Local learning sample collection enabled.' if values.enabled else 'Local learning sample collection disabled.',
                'enabled':monitor.settings.learning.enabled}
    if name=='configure_bed_guard':
        values=BedGuardOptions.model_validate(args)
        patch=values.model_dump(exclude_unset=True)
        if not patch:raise ValueError('Specify whether the bed guard is enabled or the resume mode.')
        updated=BedGuardConfig.model_validate({**monitor.settings.bed_guard.model_dump(),**patch})
        result=await asyncio.to_thread(monitor.configure_bed_guard,updated)
        return {'message':'Bed-guard preference saved. Empty-bed reference and manual bed-clear confirmation remain user-only setup actions.','bed_guard':result}
    if name=='configure_lighting':
        values=LightingPreference.model_validate(args)
        result=await asyncio.to_thread(monitor.configure_lighting,values.enabled)
        return {'message':'Keep chamber light on while printing preference saved. Saving did not send a printer command.',**result}
    if name=='configure_power_recovery':
        values=RecoveryPreference.model_validate(args)
        updated=PowerRecoveryConfig.model_validate({**monitor.settings.power_recovery.model_dump(),**values.model_dump(exclude_unset=True)})
        state=await asyncio.to_thread(monitor.configure_power_recovery,updated)
        return {'message':'Power-recovery preference saved. Recovery sends only the standard Bambu Resume request when the saved readiness checks pass; saving did not send a printer command.',
                'settings':monitor.settings.power_recovery.model_dump(),'status':state}
    if name=='printer_command':
        values=PrinterCommand.model_validate(args)
        if values.action in {'resume','stop'} and not confirmed:
            return confirmation(monitor,name,values.model_dump(),'Resume print' if values.action=='resume' else 'Cancel print',
                                ('Remove the previous part and inspect the full build plate. Clicking Resume confirms BED IS EMPTY and resumes the paused job.' if monitor.bed_guard.holding() else 'Inspect the print and clear any obstruction before resuming.') if values.action=='resume' else 'This stops the current print. It must be started again from the beginning.')
        confirm='CANCEL PRINT' if values.action=='stop' and confirmed else 'BED IS EMPTY' if values.action=='resume' and confirmed and monitor.bed_guard.holding() else ''
        return await command(request,PrinterAction(action=values.action,confirm=confirm))
    if name=='device_control':return await device_control(request,explicit_device_control(args))
    if name=='set_auto_arm':
        values=AutoArmValue.model_validate(args)
        return await asyncio.to_thread(monitor.configure_auto_arm,values.enabled)
    if name=='send_print_file':
        values=SendFile.model_validate(args)
        return await send_file(request,values.file_id)
    if name=='start_print_file':
        if 'confirm' in args:raise ValueError('Use the app confirmation card to start a print.')
        values=StartFile.model_validate({**args,'confirm':'START PRINT'})
        record=monitor.print_files.get(values.file_id)
        if not confirmed:
            return confirmation(monitor,name,args,'Start print',f"Start {record['filename']} · Plate {values.plate} · AMS {'on' if values.use_ams else 'off'} · mapping {values.ams_mapping}. Review these choices before starting.")
        return await start_print(request,values.file_id,StartPrint.model_validate(values.model_dump(exclude={'file_id'})))
    raise ValueError('Unknown assistant tool.')


@router.get('/settings')
async def settings(request:Request):return request.app.state.monitor.gemini.status()


@router.put('/settings')
async def save_settings(request:Request,values:GeminiSettings):
    return await asyncio.to_thread(request.app.state.monitor.gemini.configure,values)


@router.get('/models')
async def models(request:Request):return await asyncio.to_thread(request.app.state.monitor.gemini.models)


@router.get('/chat')
async def history(request:Request):return request.app.state.monitor.gemini.history()


@router.delete('/chat')
async def clear_chat(request:Request):return await asyncio.to_thread(request.app.state.monitor.gemini.clear)


@router.post('/chat')
async def chat(request:Request,values:ChatInput):
    monitor=request.app.state.monitor
    async def dispatch(name,args):
        try:return await invoke(request,name,args)
        except ValidationError:raise ValueError('The requested control has invalid or unsupported arguments. Specify the exact settings and try again.') from None
    return await monitor.gemini.ask(monitor,values,dispatch)


@router.post('/confirm')
async def confirm_action(request:Request,values:ConfirmAction):
    monitor=request.app.state.monitor;assistant=monitor.gemini
    if not assistant.lock.acquire(False):raise RuntimeError('Wait for the current chat response or action to finish.')
    try:
        pending=assistant.pending.pop(values.confirmation_id,None)
        if not pending or pending['expires']<time.monotonic():raise ValueError('This action expired or was already attempted. Ask again to prepare a new action.')
        if pending['job']!=job_identity(monitor):raise ValueError('The printer or print state changed. Ask again to prepare the action for its current state.')
        try:
            result=await invoke(request,pending['tool'],pending['args'],confirmed=True)
            detail=result.get('message') or result.get('error') or 'No completion confirmation was returned. Check printer status before repeating the action.'
        except (ValueError,RuntimeError) as error:
            detail=str(error);result={'error':detail}
        key=assistant.saved.get('api_key','')
        result=redact(result,monitor,key);detail=redact(detail,monitor,key)
        outcome=('failed' if result.get('error') else 'confirmed' if result.get('confirmed') else
                 'delivered' if result.get('delivered') else 'unconfirmed')
        for previous in assistant.messages:
            for action in previous.get('actions',[]):
                if action.get('result',{}).get('confirmation_id')==values.confirmation_id:
                    action['status']=outcome
                    action['result']={**result,'confirmation_id':values.confirmation_id,'confirmation_required':False,'message':detail}
        message={'id':uuid.uuid4().hex,'role':'assistant','at':time.time(),'text':detail,'execution':'action_results',
                 'action_receipt':{'tool':pending['tool'],'arguments':redact(pending['args'],monitor,key),'status':outcome,'result':result}}
        assistant.messages=(assistant.messages+[message])[-24:];assistant.save_history()
        return {'result':result,'message':message}
    finally:assistant.lock.release()

"""User-invoked printer controls and local file workflows."""
import asyncio
import ftplib
import json
import shutil
import threading
import time
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, File, UploadFile, Request, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from app.config import PrintDefaults
from app.lan_controls import DeviceControl, control_payload, require_lan, send_control
from app.action_history import result as history_result
from app.print_files import MAX_PRINT_UPLOAD, MAX_SD_PATH, ftps_browse, file_sha256, remote_name
from app.skip_objects import MAX_OBJECT_ID, MAX_OBJECTS, job_context, read_plan

router=APIRouter(prefix='/api')


def monitor(request):return request.app.state.monitor


class SkipObjects(BaseModel):
    model_config = ConfigDict(extra='forbid')
    review: str = Field(pattern=r'^[0-9a-f]{64}$')
    objects: list[int] = Field(min_length=1, max_length=MAX_OBJECTS - 1)
    confirm: Literal['SKIP OBJECTS']


@router.get('/printer/skip-objects')
async def list_skip_objects(request: Request):
    _, plan = await asyncio.to_thread(read_plan, monitor(request))
    return plan


@router.post('/printer/skip-objects')
async def skip_objects(request: Request, values: SkipObjects):
    service = monitor(request)

    def operation():
        key, plan = read_plan(service, include_map=False)
        if values.review != plan['review']:
            raise ValueError('The reviewed plate is no longer current. Reopen Skip Objects.')
        ids = set(values.objects)
        if len(ids) != len(values.objects) or not all(0 < value <= MAX_OBJECT_ID for value in ids):
            raise ValueError('Choose unique objects from the current plate.')
        available = {row['id'] for row in plan['objects'] if not row['skipped']}
        selectable = {row['id'] for row in plan['objects'] if row['selectable'] and not row['skipped']}

        def authorize(printer):
            current_key, _, skipped = job_context(service, printer)
            if current_key != key:
                raise ValueError('The printer changed jobs. Reopen Skip Objects.')
            if not ids <= selectable - skipped:
                raise ValueError('One or more selected objects are unavailable or already skipped.')
            if not available - skipped - ids:
                raise ValueError('Keep at least one object on the plate.')

        def confirmed(printer):
            try:
                current_key, _, skipped = job_context(service, printer)
            except (ValueError, KeyError):
                return False
            return current_key == key and ids <= skipped

        with service.lifecycle_lock:
            authorize(require_lan(service.printer))
            result = send_control(service.printer, 'print', {'command': 'skip_objects', 'obj_list': sorted(ids)},
                                  confirmed, authorize=authorize)
            result['message'] = ('Printer confirmed the selected objects were skipped.' if result['confirmed']
                                 else 'Request acknowledged. The printer has yet to report the selected objects as skipped.')
            service.record_history('action', 'Skip Objects', result['message'])
            return result

    return await asyncio.to_thread(operation)


@router.post('/printer/control')
async def device_control(request:Request,values:DeviceControl):
    service=monitor(request)
    def operation():
        with service.lifecycle_lock:
            service.set_armed(False) if service.armed else None
            section,body,expected=control_payload(service.printer,values)
            payload=service.history_context('manual',values.action,'User requested a device setting or control.',outcome='requested',evidence={'control':values.model_dump(exclude_unset=True)})
            service.record_history('action',f'Printer control requested: {values.action}',payload['history']['reason'],payload=payload)
            try:result=send_control(service.printer,section,body,expected,idle=values.action in {'jog','home','extrude','load','unload','rfid','filament','ams_options','ams_auto_refill','nozzle_hardware'})
            except (RuntimeError, ValueError) as error:
                logged = service.record_history('error',f'Printer control failed: {values.action}',str(error),
                                                payload=history_result(payload,'unconfirmed',message=str(error),confirmed=False))
                request.state.error_logged = bool(logged)
                raise
            service.record_history('action',f'Printer control: {values.action}',result['message'],payload=history_result(payload,'confirmed' if result.get('confirmed') else 'delivered',message=result['message'],confirmed=result.get('confirmed')))
            return result
    return await asyncio.to_thread(operation)


@router.get('/print-files')
async def file_list(request:Request):return await asyncio.to_thread(monitor(request).print_files.snapshot)


@router.get('/print-history')
async def print_history(request: Request, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    service = monitor(request)
    return await asyncio.to_thread(
        service.print_history.history, service.settings.printer.serial, service.print_files,
        limit=limit, offset=offset,
    )


@router.post('/print-files/import',status_code=201)
async def import_file(request:Request,file:UploadFile=File(...)):
    library=monitor(request).print_files
    identity=path=None
    try:
        identity,name,path=library.reserve(file.filename or '')
        total=0
        with path.open('xb') as target:
            path.chmod(0o600)
            while raw:=await file.read(1024*1024):
                total+=len(raw)
                if total>MAX_PRINT_UPLOAD:raise ValueError('Choose a print file under 512 MB.')
                target.write(raw)
        return await asyncio.to_thread(library.finish,identity,name,path)
    except Exception:
        if identity:shutil.rmtree(library.root/identity,ignore_errors=True)
        raise
    finally:await file.close()


@router.get('/print-files/{identity}/download')
async def download_file(request:Request,identity:str):
    library=monitor(request).print_files
    record=await asyncio.to_thread(library.get,identity)
    return FileResponse(library.path(record),filename=record['filename'],media_type='application/octet-stream')


@router.delete('/print-files/{identity}')
async def remove_file(request:Request,identity:str):
    library=monitor(request).print_files
    def operation():
        with monitor(request).slicing.lock,library.lock:
            if library.worker and library.worker.is_alive():raise ValueError('Wait for the current file transfer to finish.')
            record=library.get(identity)
            try:monitor(request).slicing.stop(identity)
            except ValueError:pass
            shutil.rmtree(library.root/record['id'])
            return {'removed':True,'message':'Removed from the local library. The printer SD copy is unchanged.'}
    return await asyncio.to_thread(operation)


@router.post('/print-files/{identity}/send',status_code=202)
async def send_file(request:Request,identity:str):
    service=monitor(request)
    def operation():
        with service.lifecycle_lock:
            require_lan(service.printer)
            if service.printer.snapshot()['telemetry']['hardware'].get('sd_card_present') is False:raise ValueError('Insert a printer SD card before transferring print files.')
            result=service.print_files.stage(identity,service.settings.printer.model_copy(deep=True))
            service.store.add('system','SD transfer started','Sending the selected file to the saved local printer. No print will start automatically.')
            return result
    return await asyncio.to_thread(operation)


class StartPrint(PrintDefaults):
    model_config=ConfigDict(extra='forbid')
    plate:int=Field(1,ge=1,le=999)
    ams_mapping:list[int]=Field(default_factory=list,max_length=16)
    confirm:Literal['START PRINT']


@router.post('/print-files/{identity}/start')
async def start_print(request:Request,identity:str,values:StartPrint):
    service=monitor(request)
    def operation():
        with service.lifecycle_lock:
            state=require_lan(service.printer,idle=True)
            service.check_bed_before_start()
            record=service.print_files.get(identity)
            if record.get('needs_slicing'):raise ValueError('Slice this model in Bambu Studio before starting a print.')
            staged=record.get('staged') or {}
            config=service.settings.printer
            if (staged.get('host'),staged.get('serial'))!=(config.host,config.serial):raise ValueError('Send this file to the currently selected printer first.')
            if file_sha256(service.print_files.path(record))!=record['sha256']:raise ValueError('This file changed since import. Import it again before printing.')
            plate=next((p for p in record['plates'] if p['number']==values.plate),None)
            if not plate:raise ValueError('Choose a sliced plate from this file.')
            model=(record.get('printer_model') or '').upper()
            if model and 'P1S' not in model and 'P1P' not in model:raise ValueError('This file was sliced for another printer model. Slice it for the P1S/P1P before printing.')
            diameter=record.get('nozzle_diameter')
            actual=state['telemetry']['hardware'].get('nozzle_diameter_mm')
            if diameter and actual is not None:
                try:
                    if abs(float(diameter)-actual)>.001:raise ValueError('The sliced file nozzle diameter differs from the installed nozzle.')
                except (TypeError,OverflowError):raise ValueError('Could not check the sliced nozzle diameter.') from None
            if record['kind']=='gcode' and values.use_ams:raise ValueError('Use a sliced 3MF to configure AMS mapping. Plain G-code uses its own material setup.')
            if values.use_ams:
                present={u['id']*4+s['slot']-1 for u in state['telemetry']['ams']['units'] for s in u['slots'] if s['present']}
                ids=[int(m['id']) for m in plate.get('materials',[]) if str(m.get('id','')).isdigit()]
                count=max(ids)+1 if 0 in ids else max(ids+[1])
                if len(values.ams_mapping)<count or any(slot not in present for slot in values.ams_mapping):raise ValueError('Map each sliced filament to a populated AMS slot.')
            path=staged['path']
            if remote_name(Path(path).name)!=path:raise ValueError('Invalid printer file path. Send the file again.')
            if record['kind']=='3mf':
                body={'command':'project_file','param':plate['path'],'url':'ftp://'+quote(path,safe='/'),'subtask_name':record['filename'],
                      'profile_id':'0','project_id':'0','subtask_id':'0','task_id':'0','bed_type':values.bed_type,'timelapse':values.timelapse,
                      'bed_leveling':values.bed_leveling,'vibration_cali':values.vibration_cali,'flow_cali':False,'layer_inspect':False,
                      'use_ams':values.use_ams,'ams_mapping':values.ams_mapping if values.use_ams else []}
            else:body={'command':'gcode_file','param':path.lstrip('/'),'subtask_name':record['filename']}
            service.set_armed(False) if service.armed else None
            service.bed_guard.require_start_clear()
            payload=service.history_context('manual','start','User confirmed starting the selected sliced print file.',outcome='requested',
                                            evidence={'control':{'file':record['filename'],'plate':values.plate,'use_ams':values.use_ams,'bed_leveling':values.bed_leveling,'vibration_cali':values.vibration_cali}})
            service.record_history('action','Print start requested',record['filename'],payload=payload)
            requested_at = time.time()
            try:result=send_control(service.printer,'print',body,lambda s:s['state'] in {'PREPARE','SLICING','RUNNING'},idle=True)
            except (RuntimeError, ValueError) as error:
                logged = service.record_history('error','Print start could not be confirmed',str(error),
                                                payload=history_result(payload,'unconfirmed',message=str(error),confirmed=False))
                request.state.error_logged = bool(logged)
                raise
            if result.get('confirmed'):
                service.link_print_history(config.serial, record, plate, path, requested_at)
            service.record_history('action','Print start result',record['filename']+' · '+result['message'],payload=history_result(payload,'confirmed' if result.get('confirmed') else 'delivered',message=result['message'],confirmed=result.get('confirmed')))
            return result
    return await asyncio.to_thread(operation)


@router.get('/printer/sd-files')
async def sd_files(request:Request,path:str=Query('/cache',max_length=MAX_SD_PATH)):
    service=monitor(request)
    def operation():
        require_lan(service.printer)
        try:return ftps_browse(service.settings.printer.model_copy(deep=True),path)
        except ftplib.all_errors:raise RuntimeError('Cannot list printer SD files. Check the SD card, access code and local FTPS connection.') from None
    return await asyncio.to_thread(operation)


class SDImport(BaseModel):
    model_config=ConfigDict(extra='forbid')
    name:str|None=Field(None,min_length=1,max_length=180)
    path:str|None=Field(None,min_length=1,max_length=MAX_SD_PATH)


@router.post('/printer/sd-files/import',status_code=202)
async def import_sd(request:Request,values:SDImport):
    service=monitor(request)
    if (values.name is None)==(values.path is None):
        raise ValueError('Choose one SD file to import.')
    def operation():
        with service.lifecycle_lock:
            require_lan(service.printer)
            return service.print_files.import_sd(values.name,service.settings.printer.model_copy(deep=True),remote_path=values.path)
    return await asyncio.to_thread(operation)

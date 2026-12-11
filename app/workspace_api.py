"""Cloud preset imports and local Bambu Studio document handoffs."""
import asyncio
from fastapi import APIRouter, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

router=APIRouter(prefix='/api')


def service(request):return request.app.state.monitor


@router.get('/cloud/presets')
async def cloud_presets(request:Request,refresh:bool=False):
    return {'presets':await asyncio.to_thread(service(request).cloud.slicer_presets,refresh)}


@router.get('/presets')
async def local_presets(request:Request):
    return await asyncio.to_thread(service(request).presets.snapshot)


class CloudPresetImport(BaseModel):
    model_config=ConfigDict(extra='forbid')
    setting_id:str=Field(min_length=1,max_length=100,pattern=r'^[A-Za-z0-9_-]+$')


@router.post('/cloud/presets/import')
async def import_cloud_preset(request:Request,values:CloudPresetImport):
    monitor=service(request)
    return await asyncio.to_thread(monitor.presets.import_cloud,monitor.cloud,values.setting_id)


class PresetSelection(BaseModel):
    model_config=ConfigDict(extra='forbid')
    printer:str|None=None
    process:str|None=None
    filament:str|None=None


@router.put('/presets/selection')
async def select_presets(request:Request,values:PresetSelection):
    return await asyncio.to_thread(service(request).presets.select,values.model_dump(exclude_unset=True))


@router.get('/presets/bundle')
async def preset_bundle(request:Request):
    raw=await asyncio.to_thread(service(request).presets.bundle)
    return Response(raw,media_type='application/zip',headers={'Content-Disposition':'attachment; filename="Printwatch-presets.bbscfg"'})


@router.get('/presets/{identity}')
async def preset_details(request:Request,identity:str):
    def read():
        presets=service(request).presets
        return {'preset':presets.get(identity),'settings':presets.config(identity)}
    return await asyncio.to_thread(read)


@router.get('/slicer')
async def slicing_status(request:Request):
    return await asyncio.to_thread(service(request).slicing.snapshot)


@router.post('/slicer/{identity}/open')
async def open_in_studio(request:Request,identity:str):
    return await asyncio.to_thread(service(request).slicing.open,identity)


@router.post('/slicer/{identity}/folder')
async def open_export_folder(request:Request,identity:str):
    return await asyncio.to_thread(service(request).slicing.folder,identity)


@router.post('/slicer/{identity}/stop')
async def stop_export_watcher(request:Request,identity:str):
    return await asyncio.to_thread(service(request).slicing.stop,identity)


class SlicedResult(BaseModel):
    model_config=ConfigDict(extra='forbid')
    result_id:str=Field(pattern=r'^[a-f0-9]{32}$')


@router.post('/slicer/{identity}/result')
async def attach_sliced_result(request:Request,identity:str,values:SlicedResult):
    return await asyncio.to_thread(service(request).slicing.attach,identity,values.result_id)

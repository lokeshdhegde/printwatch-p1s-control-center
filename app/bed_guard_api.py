"""Bed-clear guard configuration and explicit empty-bed setup."""
import asyncio
import time
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from typing import Literal
from app.config import BedGuardConfig

router=APIRouter(prefix='/api/bed-guard')


class EmptyBed(BaseModel):
    model_config=ConfigDict(extra='forbid')
    confirm:Literal['BED IS EMPTY']


def context(monitor):
    monitor.bed_guard.context(monitor.settings.printer.serial,monitor.camera_fingerprint(),monitor.settings.bed_guard)


@router.get('')
async def status(request:Request):
    monitor=request.app.state.monitor;context(monitor)
    return {'settings':monitor.settings.bed_guard.model_dump(),'status':monitor.bed_guard.snapshot()}


@router.put('/settings')
async def settings(request:Request,values:BedGuardConfig):
    monitor=request.app.state.monitor
    state=await asyncio.to_thread(monitor.configure_bed_guard,values)
    return {'settings':monitor.settings.bed_guard.model_dump(),'status':state}


@router.post('/reference')
async def reference(request:Request,values:EmptyBed):
    monitor=request.app.state.monitor
    def operation():
        with monitor.lifecycle_lock:
            context(monitor)
            image,sequence,captured=monitor.camera.latest()
            if not monitor.running or image is None or not captured or time.monotonic()-captured>=5:
                raise ValueError('Start camera monitoring and wait for a fresh frame before capturing the empty bed.')
            monitor.bed_guard.calibrate(image,monitor.printer.snapshot(),values.confirm)
            monitor.store.add('system','Empty-bed reference saved','Reference is private and local. Confirm the region covers the full build surface before enabling automatic resume.')
            return monitor.bed_guard.snapshot()
    return await asyncio.to_thread(operation)


@router.get('/reference.png')
async def reference_image(request:Request):
    monitor=request.app.state.monitor;context(monitor)
    path=monitor.bed_guard.root/(monitor.bed_guard.scope+'.png')
    if not path.is_file():raise HTTPException(404,'No empty-bed reference for this camera view.')
    return FileResponse(path,media_type='image/png')


@router.post('/clear')
async def clear(request:Request,values:EmptyBed):
    monitor=request.app.state.monitor
    def operation():
        with monitor.lifecycle_lock:
            context(monitor);monitor.bed_guard.manual_clear(monitor.printer.snapshot(),values.confirm)
            monitor.store.add('system','Bed manually confirmed clear','User confirmed removal of the previous part. No printer command was sent.')
            return monitor.bed_guard.snapshot()
    return await asyncio.to_thread(operation)

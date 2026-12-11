"""Read and acknowledge diagnostics. Acknowledgment never changes the printer."""
import asyncio
import json
from fastapi import APIRouter, Request, Query
from fastapi.responses import Response

router=APIRouter(prefix='/api/errors')


def snapshot(request):
    monitor=request.app.state.monitor
    monitor.collect_printer_errors()
    return monitor.errors.snapshot(monitor.printer.snapshot(),monitor.settings.printer.serial)


@router.get('')
async def errors(request:Request):return await asyncio.to_thread(snapshot,request)


@router.get('/export')
async def export(request:Request):
    data=await asyncio.to_thread(snapshot,request)
    return Response(json.dumps(data,indent=2),media_type='application/json',headers={'Content-Disposition':'attachment; filename="printwatch-errors.json"'})


@router.get('/lookup')
async def lookup(request:Request,code:str=Query(min_length=1,max_length=80)):
    return request.app.state.monitor.errors.catalog.lookup(code)


@router.get('/search')
async def search(request:Request,q:str=Query('',max_length=120)):
    return await asyncio.to_thread(request.app.state.monitor.errors.catalog.search,q)


@router.post('/catalog/refresh')
async def refresh(request:Request):
    return await asyncio.to_thread(request.app.state.monitor.errors.catalog.refresh)


@router.post('/acknowledge-all')
async def acknowledge_all(request:Request):return await asyncio.to_thread(request.app.state.monitor.errors.acknowledge)


@router.post('/{identity}/acknowledge')
async def acknowledge(request:Request,identity:str):return await asyncio.to_thread(request.app.state.monitor.errors.acknowledge,identity)

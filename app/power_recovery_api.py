"""Live, persistent power-recovery preferences; no command is sent by saving."""
import asyncio
from fastapi import APIRouter, Request
from app.config import PowerRecoveryConfig

router=APIRouter(prefix='/api/power-recovery')


@router.get('')
async def status(request:Request):
    monitor=request.app.state.monitor
    return {'settings':monitor.settings.power_recovery.model_dump(),'status':monitor.power_recovery.snapshot()}


@router.put('/settings')
async def settings(request:Request,values:PowerRecoveryConfig):
    monitor=request.app.state.monitor
    updated=PowerRecoveryConfig.model_validate({**monitor.settings.power_recovery.model_dump(),**values.model_dump(exclude_unset=True)})
    state=await asyncio.to_thread(monitor.configure_power_recovery,updated)
    return {'settings':monitor.settings.power_recovery.model_dump(),'status':state}


@router.post('/cancel')
async def cancel(request:Request):
    monitor=request.app.state.monitor
    def operation():
        with monitor.lifecycle_lock:
            monitor.power_recovery.cancel(inhibit=True)
            monitor.store.add('system','Power recovery cancelled','Automatic recovery for this interruption was cancelled. No printer command was sent.')
        return monitor.power_recovery.snapshot()
    return await asyncio.to_thread(operation)

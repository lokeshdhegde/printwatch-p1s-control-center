"""A saved illumination preference; independent of print/motion controls."""
import asyncio
from fastapi import APIRouter,Request
from pydantic import BaseModel,ConfigDict

router=APIRouter(prefix='/api/lighting')


class LightingPreference(BaseModel):
    model_config=ConfigDict(extra='forbid')
    enabled:bool


@router.get('')
async def status(request:Request):
    monitor=request.app.state.monitor
    return {'settings':monitor.settings.lighting.model_dump(),'status':monitor.automatic_light.snapshot()}


@router.put('/settings')
async def settings(request:Request,values:LightingPreference):
    monitor=request.app.state.monitor
    return await asyncio.to_thread(monitor.configure_lighting,values.enabled)

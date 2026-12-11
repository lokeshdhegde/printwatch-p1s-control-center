import asyncio
from fastapi import APIRouter, Request
from app.config import save_settings
from app.dashboard_layout import DashboardLayout

router=APIRouter(prefix='/api/dashboard')


@router.get('/layout')
async def layout(request:Request):
    return request.app.state.monitor.settings.dashboard.model_dump()


@router.put('/layout')
async def save_layout(request:Request,values:DashboardLayout):
    monitor=request.app.state.monitor
    def save():
        with monitor.lifecycle_lock,monitor.lock:
            settings=monitor.settings.model_copy(deep=True);settings.dashboard=values
            save_settings(settings);monitor.settings=settings
        return values.model_dump()
    return await asyncio.to_thread(save)

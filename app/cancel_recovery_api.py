"""Local downloads and preparation for the cancelled-print recovery page."""
import asyncio
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from app.continuation import generator_available


router = APIRouter(prefix="/api/cancel-recovery")
Identity = Annotated[str, Path(pattern=r"^[a-f0-9]{32}$")]


class Preparation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    last_completed_layer: int = Field(strict=True, ge=1, le=100000)
    part_attached: Literal[True]
    plate_unmoved: Literal[True]
    z_reference_known: Literal[True]


@router.get("")
def cancelled_prints(request: Request):
    monitor = request.app.state.monitor
    return {
        "items": monitor.cancel_recovery.items(monitor.settings.printer.serial),
        "generator_available": generator_available(),
        "bed_guard_enabled": monitor.settings.bed_guard.enabled,
    }


@router.get("/{identity}/source")
def original(request: Request, identity: Identity):
    monitor = request.app.state.monitor
    record, directory = monitor.cancel_recovery.lookup(monitor.settings.printer.serial, identity)
    return FileResponse(directory / "original.3mf", filename=record["filename"], media_type="application/octet-stream")


@router.get("/{identity}/frame.jpg")
def saved_frame(request: Request, identity: Identity):
    monitor = request.app.state.monitor
    _, directory = monitor.cancel_recovery.lookup(monitor.settings.printer.serial, identity)
    frame = directory / "frame.jpg"
    if not frame.is_file():
        raise ValueError("No fresh camera frame was saved for this print.")
    return FileResponse(frame, media_type="image/jpeg")


@router.post("/{identity}/prepare")
async def prepare(request: Request, identity: Identity, values: Preparation):
    monitor = request.app.state.monitor
    return await asyncio.to_thread(monitor.cancel_recovery.prepare, monitor, identity, values.last_completed_layer)


@router.get("/{identity}/continuation/{artifact}")
def continuation(request: Request, identity: Identity, artifact: Identity):
    monitor = request.app.state.monitor
    record, directory = monitor.cancel_recovery.lookup(monitor.settings.printer.serial, identity)
    path = directory / (artifact + ".gcode.3mf")
    if record["retired"] or not path.is_file():
        raise ValueError("This continuation is no longer available.")
    return FileResponse(
        path, filename=monitor.cancel_recovery.filename(record), media_type="application/octet-stream",
    )

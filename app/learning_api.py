from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from app.config import LearningConfig, save_settings
from app.detector import MAX_UPLOAD, decode_image
from app.learning import Annotation, Box, checked_id

router = APIRouter(prefix="/api/learning")


@router.get("")
async def status(request: Request):
    monitor = request.app.state.monitor
    def read():
        profile = monitor.settings.learning.profile
        return {"settings":monitor.settings.learning.model_dump(),"stats":monitor.examples.stats(profile),
                "jobs":[j for j in monitor.training.jobs() if j["profile"]==profile][:10],
                "active_model":monitor.detector.checkpoint_version,"warning":monitor.training.warning}
    return await asyncio.to_thread(read)


@router.put("/settings")
async def settings(request: Request, values: LearningConfig):
    monitor = request.app.state.monitor
    def update():
        with monitor.lifecycle_lock:
            if values.profile != monitor.settings.learning.profile:
                monitor.require_idle()
                if monitor.videos.active or monitor.training.active:
                    raise ValueError("Finish video testing and training before changing camera profiles.")
                monitor.activate_model("base")
            monitor.settings.learning = values
            save_settings(monitor.settings)
            return values.model_dump()
    return await asyncio.to_thread(update)


@router.get("/examples")
async def examples(request: Request, offset: int=0, status: Literal["all","pending","reviewed"]="pending"):
    monitor = request.app.state.monitor
    rows = await asyncio.to_thread(monitor.examples.list,monitor.settings.learning.profile)
    rows = [r for r in rows if status=="all" or (r["label"]=="pending" if status=="pending" else r["label"] not in {"pending","ignore"})]
    offset = max(0,min(500,offset))
    return {"total":len(rows),"examples":[monitor.examples.public(r) for r in rows[offset:offset+50]]}


@router.get("/examples/{sample_id}/image.jpg")
async def image(request: Request, sample_id: str):
    monitor = request.app.state.monitor
    monitor.examples.get(sample_id)
    return FileResponse(monitor.examples.root/"frames"/(checked_id(sample_id)+".jpg"),media_type="image/jpeg")


@router.put("/examples/{sample_id}")
async def annotate(request: Request, sample_id: str, values: Annotation):
    return await asyncio.to_thread(request.app.state.monitor.examples.annotate,sample_id,values)


class Crop(BaseModel):
    box: list[float] = Field(min_length=4,max_length=4)
    label: Literal["normal","normal_first_layer"]
    print_group: str


@router.post("/examples/{sample_id}/crop")
async def crop(request: Request, sample_id: str, values: Crop):
    return await asyncio.to_thread(request.app.state.monitor.examples.healthy_crop,sample_id,values.box,values.label,values.print_group)


@router.post("/capture")
async def capture(request: Request):
    monitor = request.app.state.monitor
    image,_,at = monitor.camera.latest()
    import time
    if image is None or not at or time.monotonic()-at > 10:
        raise ValueError("Start a camera and wait for a fresh frame before saving an example.")
    sample_id = await asyncio.to_thread(monitor.collect_example,image,monitor.result or {},source="live",session=monitor.learning_session,force=True)
    if not sample_id:
        raise ValueError(monitor.examples.warning or "Frame could not be saved.")
    return monitor.examples.public(monitor.examples.get(sample_id))


@router.post("/upload")
async def upload(request: Request, file: UploadFile=File(...)):
    try:
        raw = await file.read(MAX_UPLOAD+1)
    finally:
        await file.close()
    monitor = request.app.state.monitor
    image = await asyncio.to_thread(decode_image,raw)
    sample_id = await asyncio.to_thread(monitor.collect_example,image,{},source="upload",session="manual-uploads",force=True)
    if not sample_id:
        raise ValueError(monitor.examples.warning or "Frame could not be saved.")
    return monitor.examples.public(monitor.examples.get(sample_id))


@router.get("/export")
async def export(request: Request):
    monitor = request.app.state.monitor
    def prepare():
        directory = Path(tempfile.mkdtemp(prefix="export-",dir=monitor.examples.root))
        try:
            monitor.examples.snapshot(monitor.settings.learning.profile,directory/"dataset",require_split=False)
            archive = shutil.make_archive(str(directory/"printwatch-reviewed"),"zip",directory/"dataset")
            return directory,archive
        except BaseException:
            shutil.rmtree(directory,ignore_errors=True)
            raise
    directory,archive = await asyncio.to_thread(prepare)
    return FileResponse(archive,filename="printwatch-reviewed-dataset.zip",background=BackgroundTask(shutil.rmtree,directory))


class Train(BaseModel):
    epochs: int = Field(10,ge=1,le=50)
    device: Literal["cpu","mps"] = "cpu"


@router.post("/train",status_code=202)
async def train(request: Request, values: Train):
    monitor = request.app.state.monitor
    def start():
        with monitor.lifecycle_lock:
            monitor.require_idle()
            if monitor.videos.active:
                raise ValueError("Finish the video test before starting training.")
            return monitor.training.start(monitor.settings.learning.profile,monitor.settings.detection,epochs=values.epochs,device=values.device,camera_fingerprint=monitor.camera_fingerprint())
    return await asyncio.to_thread(start)


@router.post("/models/{version}/activate")
async def activate(request: Request, version: str):
    monitor = request.app.state.monitor
    def change():
        with monitor.lifecycle_lock:
            monitor.activate_model(version)
            return {"active_model":monitor.detector.checkpoint_version,"armed":False}
    return await asyncio.to_thread(change)


@router.post("/models/{version}/cancel")
async def cancel(request: Request, version: str):
    request.app.state.monitor.training.cancel(version)
    return {"stopping":True}

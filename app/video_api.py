from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, field_validator

from app.config import CameraConfig, DetectionConfig
from app.videos import MAX_VIDEO_BYTES, SUFFIXES, is_video_header

router = APIRouter(prefix="/api/videos")


def manager(request):
    return request.app.state.monitor.videos


def checked_id(job_id):
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise HTTPException(404, "Video test not found.")
    return job_id


def reserve(request, source, name, confidence, fps, duration=600, stage="unknown"):
    monitor = request.app.state.monitor
    with monitor.lifecycle_lock:
        if monitor.running or monitor.action_in_progress:
            raise ValueError("Stop live printer monitoring before starting a video test. This keeps its camera analysis responsive.")
        if monitor.training.active:
            raise ValueError("Wait for local training to finish before testing video.")
        settings = monitor.settings.detection.model_copy(deep=True)
        settings.confidence = DetectionConfig(confidence=confidence).confidence
        settings.stage = stage
        job_id = monitor.videos.reserve(source, name, settings, fps, duration)
    return job_id, settings


@router.get("")
async def recent(request: Request):
    return manager(request).recent()


@router.post("/upload", status_code=202)
async def upload(request: Request, file: UploadFile = File(...), confidence: float = Form(.55), sample_fps: float = Form(2),
                 stage: Literal["unknown", "first_layer", "later"] = Form("unknown")):
    name = Path(file.filename or "video.mp4").name
    job_id = None
    try:
        if Path(name).suffix.lower() not in SUFFIXES:
            raise ValueError("Choose an MP4, MOV, M4V, AVI, MKV, or WebM video.")
        header = await file.read(65536)
        if not is_video_header(header):
            raise ValueError("This file is not a supported video. Try an MP4 with H.264 video.")
        job_id, settings = reserve(request, "file", name, confidence, sample_fps, stage=stage)
        jobs = manager(request)
        total = len(header)
        if total > MAX_VIDEO_BYTES:
            raise ValueError("Choose a video smaller than 200 MB.")
        with (jobs.root / job_id / "input.video").open("wb") as output:
            output.write(header)
            while chunk := await file.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_VIDEO_BYTES:
                    raise ValueError("Choose a video smaller than 200 MB.")
                if jobs.stop_event.is_set():
                    raise ValueError("Video upload cancelled.")
                output.write(chunk)
        jobs.start(job_id, settings)
        return jobs.public(job_id)
    except BaseException:
        if job_id:
            manager(request).fail_upload(job_id, "Video upload did not complete.")
        raise
    finally:
        await file.close()


class StreamTest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    confidence: float = Field(.55, ge=.1, le=.95)
    sample_fps: float = Field(2, ge=.5, le=5)
    duration_seconds: int = Field(60, ge=5, le=600)
    stage: Literal["unknown", "first_layer", "later"] = "unknown"

    @field_validator("url")
    @classmethod
    def stream_url(cls, value):
        return CameraConfig(kind="stream", url=value).url


@router.post("/stream", status_code=202)
async def stream(request: Request, values: StreamTest):
    job_id, settings = reserve(request, "stream", "Live stream test", values.confidence, values.sample_fps, values.duration_seconds, values.stage)
    manager(request).start(job_id, settings, values.url)
    return manager(request).public(job_id)


@router.get("/{job_id}")
async def status(request: Request, job_id: str):
    try:
        return manager(request).public(checked_id(job_id))
    except KeyError:
        raise HTTPException(404, "Video test not found.")


@router.post("/{job_id}/stop")
async def stop(request: Request, job_id: str):
    try:
        return manager(request).stop(checked_id(job_id))
    except KeyError:
        raise HTTPException(404, "Video test not found.")


@router.get("/{job_id}/result")
async def result(request: Request, job_id: str):
    jobs = manager(request)
    checked_id(job_id)
    with jobs.lock:
        if job_id not in jobs.jobs:
            raise HTTPException(404)
        raw = json.dumps(jobs.jobs[job_id], indent=2)
    return Response(raw, media_type="application/json", headers={"Content-Disposition": 'attachment; filename="printwatch-video-result.json"'})


@router.get("/{job_id}/{filename}")
async def media(request: Request, job_id: str, filename: Literal["preview.jpg", "annotated.mp4"]):
    jobs = manager(request)
    checked_id(job_id)
    if job_id not in jobs.jobs:
        raise HTTPException(404)
    path = jobs.root / job_id / ("latest.jpg" if filename == "preview.jpg" else filename)
    if not path.is_file():
        raise HTTPException(404, "Video output is not ready yet.")
    if filename == "preview.jpg":
        return Response(path.read_bytes(), media_type="image/jpeg")
    return FileResponse(path, media_type="image/jpeg" if filename.endswith("jpg") else "video/mp4")

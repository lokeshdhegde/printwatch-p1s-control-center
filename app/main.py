from __future__ import annotations

import asyncio
import json
import re
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, Query
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, SecretStr, ValidationError, field_validator
from typing import Literal
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.config import DATA, ROOT, DetectionConfig
from app.detector import MAX_UPLOAD, decode_image
from app.service import Monitor
from app.action_history import result as history_result
from app.video_api import router as video_router
from app.learning_api import router as learning_router
from app.printer_api import router as printer_router
from app.workspace_api import router as workspace_router
from app.gemini_api import router as gemini_router
from app.errors_api import router as errors_router
from app.bed_guard_api import router as bed_guard_router
from app.power_recovery_api import router as power_recovery_router
from app.lighting_api import router as lighting_router
from app.dashboard_api import router as dashboard_router
from app.cancel_recovery_api import router as cancel_recovery_router
from app.status_lamp import StatusLamp
from app.status_lamp_api import router as status_lamp_router


@asynccontextmanager
async def lifespan(application):
    monitor = Monitor()
    application.state.monitor = monitor
    monitor.launch()
    status_lamp = StatusLamp(monitor, DATA)
    application.state.status_lamp = status_lamp
    status_lamp.start()
    try:
        yield
    finally:
        await status_lamp.close()
        await asyncio.to_thread(monitor.close)


app = FastAPI(title="Printwatch Local", lifespan=lifespan)
app.include_router(video_router)
app.include_router(learning_router)
app.include_router(printer_router)
app.include_router(workspace_router)
app.include_router(gemini_router)
app.include_router(errors_router)
app.include_router(bed_guard_router)
app.include_router(power_recovery_router)
app.include_router(lighting_router)
app.include_router(dashboard_router)
app.include_router(cancel_recovery_router)
app.include_router(status_lamp_router)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]", "testserver"])


@app.middleware("http")
async def local_requests(request: Request, call_next):
    if request.method in {"POST", "PUT", "DELETE", "PATCH"}:
        origin = request.headers.get("origin")
        if request.headers.get("x-printwatch-request") != "1" or (origin and urlsplit(origin).netloc != request.headers.get("host")):
            return JSONResponse({"detail": "Use the local Printwatch dashboard to make changes."}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'self'; object-src 'none'; base-uri 'self'"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def record_api_error(request,detail):
    if request.method not in {'POST','PUT','PATCH','DELETE'} or not request.url.path.startswith('/api/'):return
    if request.url.path.startswith('/api/status-lamp') or getattr(request.state, 'error_logged', False):return
    monitor=getattr(request.app.state,'monitor',None)
    if monitor is None:return
    group='Gemini' if request.url.path.startswith('/api/gemini/') else 'Printer' if '/printer/' in request.url.path else 'Application'
    try:monitor.store.add('error',group+' request failed',str(detail))
    except Exception:pass


@app.exception_handler(ValueError)
async def invalid_value(request, error):
    record_api_error(request,str(error))
    return JSONResponse({"detail": str(error)}, status_code=400)


@app.exception_handler(RequestValidationError)
async def invalid_request(request, error):
    record_api_error(request,'Invalid request fields: '+ '; '.join(item['msg'] for item in error.errors()))
    # FastAPI's default validation response can echo submitted values, including credentials.
    return JSONResponse({"detail": [{"loc": item["loc"], "msg": item["msg"], "type": item["type"]}
                                    for item in error.errors()]}, status_code=422)


@app.exception_handler(RuntimeError)
async def unavailable(request, error):
    record_api_error(request,str(error))
    return JSONResponse({"detail": str(error)}, status_code=409)


@app.exception_handler(HTTPException)
async def http_error(request,error):
    if error.status_code>=400:record_api_error(request,error.detail)
    return JSONResponse({'detail':error.detail},status_code=error.status_code,headers=error.headers)


@app.exception_handler(Exception)
async def unexpected_error(request,error):
    record_api_error(request,'Unexpected '+type(error).__name__+': '+str(error))
    return JSONResponse({'detail':'An unexpected application error occurred. See Errors & diagnostics for details.'},status_code=500)


def service(request: Request) -> Monitor:
    return request.app.state.monitor


@app.get("/api/state")
async def state(request: Request):
    return {**service(request).snapshot(), "features": {"skip_objects": True}}


class AutoArm(BaseModel):
    enabled: bool


@app.put("/api/auto-arm")
async def auto_arm(request: Request, values: AutoArm):
    return await asyncio.to_thread(service(request).configure_auto_arm, values.enabled)


@app.get("/api/print-preview/{identity}.png")
async def print_preview(request: Request, identity: str):
    if not re.fullmatch(r"[a-f0-9]{32}", identity):
        raise HTTPException(404, "Preview not found.")
    path = service(request).current_preview.root / (identity + ".png")
    if not path.is_file():
        raise HTTPException(404, "Preview is not available yet.")
    return FileResponse(path, media_type="image/png")


@app.put("/api/settings")
async def settings(request: Request, values: dict):
    monitor = service(request)
    def configure():
        with monitor.lifecycle_lock:
            return monitor.configure(values)
    try:
        return await asyncio.to_thread(configure)
    except ValidationError as error:
        raise HTTPException(400, "Invalid settings: " + "; ".join(item["msg"] for item in error.errors()))


@app.post("/api/printer/connect")
async def connect(request: Request):
    monitor = service(request)
    def operation():
        with monitor.lifecycle_lock:
            return monitor.connect_printer()
    return await asyncio.to_thread(operation)


class CloudLogin(BaseModel):
    account: str = Field(min_length=3, max_length=320)
    password: SecretStr = Field(default_factory=lambda: SecretStr(""))
    region: Literal["global", "china"] = "global"
    method: Literal["password", "email_code"] = "password"

    @field_validator("account")
    @classmethod
    def email_account(cls, value):
        value = value.strip()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("Enter the email address for your Bambu account.")
        return value


class CloudCode(BaseModel):
    code: str = Field(pattern=r"^[0-9]{6,8}$")


class CloudDevice(BaseModel):
    serial: str = Field(pattern=r"^[A-Za-z0-9]{1,40}$")
    connection_mode: Literal["cloud", "lan"] = "cloud"


@app.get("/api/cloud/status")
async def cloud_status(request: Request):
    return service(request).cloud.status()


@app.post("/api/cloud/login")
async def cloud_login(request: Request, values: CloudLogin):
    monitor = service(request)
    password = values.password.get_secret_value()
    if not password and values.method == "password":
        password = monitor.cloud.remembered_password(values.account, values.region)
    if values.method == "password" and not 1 <= len(password) <= 512:
        raise ValueError("Enter your Bambu password, or choose email-code sign-in.")
    def operation():
        with monitor.lifecycle_lock:
            monitor.prepare_cloud_change()
            return monitor.cloud.login(values.account, password, values.region, values.method)
    return await asyncio.to_thread(operation)


@app.post("/api/cloud/verify")
async def cloud_verify(request: Request, values: CloudCode):
    monitor = service(request)
    def operation():
        with monitor.lifecycle_lock:
            monitor.require_idle()
            return monitor.cloud.verify(values.code)
    return await asyncio.to_thread(operation)


@app.post("/api/cloud/resend")
async def cloud_resend(request: Request):
    monitor = service(request)
    def operation():
        with monitor.lifecycle_lock:
            monitor.require_idle()
            return monitor.cloud.resend_code()
    return await asyncio.to_thread(operation)


@app.post("/api/cloud/logout")
async def cloud_logout(request: Request):
    monitor = service(request)
    def operation():
        with monitor.lifecycle_lock:
            monitor.prepare_cloud_change()
            return monitor.cloud.logout()
    return await asyncio.to_thread(operation)


@app.post("/api/cloud/printers/refresh")
async def cloud_refresh(request: Request):
    return await asyncio.to_thread(service(request).cloud.refresh_devices)


@app.post("/api/cloud/forget")
async def cloud_forget(request: Request):
    monitor = service(request)
    def operation():
        with monitor.lifecycle_lock:
            monitor.prepare_cloud_change()
            return monitor.cloud.logout(forget=True)
    return await asyncio.to_thread(operation)


@app.post("/api/camera/discover")
async def camera_discover(request: Request):
    monitor = service(request)
    def operation():
        with monitor.lifecycle_lock:
            return monitor.discover_camera(force=True)
    return await asyncio.to_thread(operation)


@app.post("/api/cloud/printers/select")
async def cloud_select(request: Request, values: CloudDevice):
    monitor = service(request)
    def operation():
        with monitor.lifecycle_lock:
            return monitor.select_cloud_printer(values.serial, values.connection_mode)
    return await asyncio.to_thread(operation)


class PrinterAction(BaseModel):
    action: str
    confirm: str = ""


@app.post("/api/printer/command")
async def command(request: Request, values: PrinterAction):
    monitor = service(request)
    if values.action == "stop" and values.confirm != "CANCEL PRINT":
        raise ValueError("Explicit confirmation is required to cancel a print.")
    def operation():
        with monitor.lifecycle_lock:
            if values.action in {'pause','resume','stop'}:monitor.power_recovery.cancel(inhibit=values.action!='resume')
            monitor.bed_guard.context(monitor.settings.printer.serial,monitor.camera_fingerprint(),monitor.settings.bed_guard)
            if values.action=='resume' and monitor.bed_guard.holding():
                if values.confirm!='BED IS EMPTY':raise ValueError('Bed-clear guard: remove the previous part, then confirm the bed empty before resuming.')
                monitor.bed_guard.manual_clear(monitor.printer.snapshot(),'BED IS EMPTY')
            monitor.set_armed(False) if monitor.armed else None
            payload=monitor.history_context('manual',values.action,'User requested this printer command through the app.',outcome='requested')
            monitor.record_history('action','Manual '+values.action.replace('_',' ')+' requested',payload['history']['reason'],payload=payload)
            recovery_candidate = None
            outcome = None

            def capture_then_send(send):
                nonlocal recovery_candidate
                try:
                    recovery_candidate = monitor.cancel_recovery.capture(monitor)
                except Exception:
                    # A storage or camera failure must never prevent Stop.
                    pass
                return send()

            try:
                if values.action == 'stop':
                    outcome = monitor.printer.command('stop', dispatch=capture_then_send)
                else:
                    outcome = monitor.printer.command(values.action)
                monitor.record_history("action", f"Manual {values.action.replace('_', ' ')}", outcome["message"],payload=history_result(payload,'confirmed' if outcome.get('confirmed') else 'delivered',message=outcome['message'],confirmed=outcome.get('confirmed')))
            except Exception as error:
                monitor.record_history("error", "Printer command failed", str(error),payload=history_result(payload,'unconfirmed',message=str(error),confirmed=False))
                raise
            finally:
                if recovery_candidate is not None:
                    try:
                        saved_recovery = monitor.cancel_recovery.commit(monitor, recovery_candidate, outcome)
                    except Exception:
                        saved_recovery = None
                        if outcome is not None:
                            outcome['message'] += ' Recovery details could not be saved.'
                    if saved_recovery and outcome is not None:
                        outcome['cancel_recovery_id'] = saved_recovery['id']
            return outcome
    return await asyncio.to_thread(operation)


@app.post("/api/monitor/{action}")
async def monitor_action(request: Request, action: str):
    monitor = service(request)
    def operation():
        with monitor.lifecycle_lock:
            actions = {"start": monitor.start, "stop": monitor.stop, "arm": lambda: monitor.set_armed(True),
                       "disarm": lambda: monitor.set_armed(False), "reset": monitor.reset_alert}
            if action not in actions:
                raise ValueError("Unknown monitor action.")
            actions[action]()
            return monitor.snapshot()
    return await asyncio.to_thread(operation)


async def upload_bytes(file: UploadFile):
    raw = await file.read(MAX_UPLOAD + 1)
    await file.close()
    return raw


@app.post("/api/test-image")
async def test_image(request: Request, file: UploadFile = File(...), confidence: float = Form(0.55),
                     stage: Literal["unknown", "first_layer", "later"] = Form("unknown")):
    monitor = service(request)
    raw = await upload_bytes(file)
    def analyze():
        image = decode_image(raw)
        # Image tests are deliberately independent of the monitoring policy and printer commands.
        config = monitor.settings.detection.model_copy(deep=True)
        config.confidence = DetectionConfig(confidence=confidence).confidence
        config.stage = stage
        result, annotated = monitor.detector.predict(image, config)
        result["learning_example_id"] = monitor.collect_example(image,result,source="image",session="image-tests",force=False)
        event_id = monitor.store.add("test", f"Image test: {result['count']} detection{'s' if result['count'] != 1 else ''}",
                                     "Image test only. No printer commands.", annotated, result)
        return {**result, "id": event_id, "image_url": f"/api/images/{event_id}.jpg", "printer_actions": False}
    return await asyncio.to_thread(analyze)


@app.post("/api/camera/frame")
async def browser_frame(request: Request, file: UploadFile = File(...)):
    monitor = service(request)
    if not monitor.running or monitor.settings.camera.kind != "browser":
        raise ValueError("Start monitoring with Browser camera selected first.")
    raw = await upload_bytes(file)
    await asyncio.to_thread(monitor.camera.push, await asyncio.to_thread(decode_image, raw))
    return {"accepted": True}


@app.get("/api/frame.jpg")
async def frame(request: Request):
    monitor = service(request)
    if not monitor.annotated:
        raise HTTPException(404, "No analyzed frame yet.")
    return Response(monitor.annotated, media_type="image/jpeg")


@app.get("/api/live.mjpg")
async def live(request: Request):
    monitor = service(request)
    async def frames():
        previous = None
        while not await request.is_disconnected():
            current = monitor.annotated
            if current and current is not previous:
                previous = current
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + current + b"\r\n"
            await asyncio.sleep(0.2)
    return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.get("/api/images/{filename}")
async def image(filename: str):
    if not re.fullmatch(r"[a-f0-9]{32}\.jpg", filename):
        raise HTTPException(404)
    path = DATA / "images" / filename
    if not path.is_file():
        raise HTTPException(404, "Snapshot no longer available.")
    return FileResponse(path, media_type="image/jpeg")


@app.get("/api/events")
async def events(request: Request):
    return service(request).store.list()


@app.get("/api/events/export")
async def export(request: Request):
    return Response(json.dumps(service(request).store.list(None), indent=2), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="printwatch-events.json"'})


@app.get('/api/events/history')
async def event_history(request:Request,limit:int=Query(50,ge=1,le=100),offset:int=Query(0,ge=0),
        category:Literal['all','automation','detection','action','test','video','error','warning','system']='all',
        source:Literal['all','detection','bed_guard','power_recovery','lighting','manual','monitor','app']='all',
        outcome:str=Query('all',max_length=32),search:str=Query('',max_length=200),
        since:float|None=Query(None,ge=0,allow_inf_nan=False),until:float|None=Query(None,ge=0,allow_inf_nan=False)):
    return service(request).store.history(limit=limit,offset=offset,category=category,source=source,outcome=outcome,search=search,since=since,until=until)


@app.get("/")
async def index():
    return FileResponse(ROOT / "app" / "static" / "index.html")


app.mount("/static", StaticFiles(directory=ROOT / "app" / "static"), name="static")

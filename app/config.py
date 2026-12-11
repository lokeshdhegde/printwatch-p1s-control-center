from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator
from app.dashboard_layout import DashboardLayout

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("PRINTWATCH_DATA", str(ROOT / "data"))).resolve()
MODEL = ROOT / "models" / "failure-detector.pt"
MODEL_REPO = "ApatheticWithoutTheA/3D-Print-Failure-Detector"
MODEL_REVISION = "ab1f9479f5561ae7b50bb50518bafc2da06b622b"
MODEL_FILENAME = "yolov11-3d-print-failure-detection"
MODEL_SHA256 = "62280c0d45c743c288f4e5906bd8dec51ca13057253c6f4f14192709bf094815"
OBICO_MODEL = ROOT / "models" / "spaghetti-obico.onnx"
OBICO_URL = "https://www.obico.io/static_pub/ml-models/model-weights-5a6b1be1fa.onnx"
OBICO_SHA256 = "0a6ebd8e30dbf6a450c50f9c0a5406f04ba7eb1c99fd5996e888c78bb383b9aa"


class PrinterConfig(BaseModel):
    auto_connect: bool = True
    connection_mode: Literal["lan", "cloud"] = "lan"
    host: str = ""
    serial: str = ""
    access_code: str = ""
    verify_tls: bool = False

    @field_validator("host")
    @classmethod
    def validate_host(cls, value):
        value = value.strip()
        if value and (len(value) > 253 or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-:" for c in value)):
            raise ValueError("Use a printer IP address or hostname, without a URL or port.")
        return value

    @field_validator("serial")
    @classmethod
    def validate_serial(cls, value):
        value = value.strip()
        if value and (len(value) > 40 or not value.isalnum()):
            raise ValueError("Serial number must contain only letters and numbers.")
        return value

    @field_validator("access_code")
    @classmethod
    def validate_code(cls, value):
        value=value.strip()
        if len(value) > 32 or not value.isascii():
            raise ValueError("Access code must be at most 32 ASCII characters.")
        return value


class CameraConfig(BaseModel):
    auto_start: bool = True
    kind: Literal["bambu", "browser", "usb", "snapshot", "stream"] = "bambu"
    url: str = ""
    usb_index: int = Field(0, ge=0, le=20)
    browser_device_id: str = Field("",max_length=512)
    browser_device_label: str = Field("",max_length=160)

    @field_validator("url")
    @classmethod
    def validate_url(cls, value):
        value = value.strip()
        if value:
            parts = urlsplit(value)
            if parts.scheme not in {"http", "https", "rtsp", "rtsps"} or not parts.hostname:
                raise ValueError("Use an http(s) snapshot/MJPEG URL or an rtsp(s) stream URL.")
        return value


class DetectionConfig(BaseModel):
    auto_arm: bool = True
    engine: Literal["ensemble", "yolo"] = "ensemble"
    tiled: bool = True
    obico_confidence: float = Field(0.4, ge=0.1, le=0.95)
    require_agreement: bool = True
    first_layer_guard: bool = True
    stage: Literal["unknown", "first_layer", "later"] = "unknown"
    confidence: float = Field(0.55, ge=0.1, le=0.95)
    pause_confidence: float = Field(0.75, ge=0.1, le=0.99)
    consecutive_frames: int = Field(3, ge=2, le=20)
    minimum_seconds: float = Field(5, ge=1, le=120)
    interval_seconds: float = Field(2, ge=0.5, le=60)
    warmup_seconds: float = Field(15, ge=0, le=300)
    pause_classes: list[Literal["spaghetti", "stringing", "zits"]] = ["spaghetti"]
    image_size: Literal[320, 416, 640] = 640
    device: Literal["cpu", "mps"] = "cpu"
    roi: list[float] | None = None

    @field_validator("roi")
    @classmethod
    def validate_roi(cls, value):
        if value is not None:
            if len(value) != 4 or not all(0 <= v <= 1 for v in value):
                raise ValueError("ROI must be four normalized coordinates between 0 and 1.")
            if value[2] - value[0] < 0.05 or value[3] - value[1] < 0.05:
                raise ValueError("ROI must have a positive width and height of at least 5%.")
        return value


class LearningConfig(BaseModel):
    enabled: bool = True
    profile: str = Field("p1s-main", pattern=r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,47}$")
    interval_seconds: float = Field(10, ge=2, le=120)


class PrintDefaults(BaseModel):
    bed_type: Literal['auto','cool_plate','eng_plate','hot_plate','textured_plate'] = 'auto'
    bed_leveling: bool = True
    vibration_cali: bool = False
    timelapse: bool = False
    use_ams: bool = True


class BedGuardConfig(BaseModel):
    enabled: bool = False
    resume_mode: Literal['manual','auto'] = 'manual'
    roi: list[float] = Field(default_factory=lambda:[.1,.25,.9,.95])
    difference_percent: float = Field(2.5,ge=.5,le=20)
    clear_frames: int = Field(5,ge=3,le=20)
    clear_seconds: float = Field(8,ge=5,le=60)

    @field_validator('roi')
    @classmethod
    def validate_bed_roi(cls,value):
        return DetectionConfig.validate_roi(value)


class PowerRecoveryConfig(BaseModel):
    enabled: bool = False
    stable_seconds: float = Field(20, ge=15, le=120)
    stable_reports: int = Field(3, ge=3, le=10)
    retry_seconds: float = Field(180, ge=60, le=1800)
    max_attempts: int = Field(3, ge=1, le=5)


class LightingConfig(BaseModel):
    enabled: bool = False


class Settings(BaseModel):
    printer: PrinterConfig = Field(default_factory=PrinterConfig)
    camera: CameraConfig = Field(default_factory=CameraConfig)
    detection: DetectionConfig = Field(default_factory=DetectionConfig)
    learning: LearningConfig = Field(default_factory=LearningConfig)
    print_defaults: PrintDefaults = Field(default_factory=PrintDefaults)
    bed_guard: BedGuardConfig = Field(default_factory=BedGuardConfig)
    power_recovery: PowerRecoveryConfig = Field(default_factory=PowerRecoveryConfig)
    lighting: LightingConfig = Field(default_factory=LightingConfig)
    dashboard: DashboardLayout = Field(default_factory=DashboardLayout)


def prepare_data():
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    DATA.chmod(0o700)
    (DATA / "images").mkdir(exist_ok=True, mode=0o700)


def load_settings() -> Settings:
    prepare_data()
    path = DATA / "settings.json"
    if path.exists():
        return Settings.model_validate_json(path.read_text())
    return Settings()


def save_settings(settings: Settings):
    prepare_data()
    path = DATA / "settings.json"
    temporary = path.with_suffix(".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as file:
        json.dump(settings.model_dump(), file, indent=2)
    temporary.replace(path)
    path.chmod(0o600)


def public_settings(settings: Settings):
    result = settings.model_dump()
    result["printer"]["access_code"] = ""
    result["printer"]["has_access_code"] = bool(settings.printer.access_code)
    result["printer"]["access_code_valid"] = len(settings.printer.access_code)==8
    # A stream URL may itself contain a password; leave it local to the settings editor.
    return result

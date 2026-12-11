from __future__ import annotations

import hashlib
import io
import os
import threading
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

from app.config import DATA, MODEL, MODEL_SHA256, ROOT, DetectionConfig
from app.ensemble import SpaghettiDetector, consolidate, inspection_views

Image.MAX_IMAGE_PIXELS = 20_000_000
MAX_UPLOAD = 12 * 1024 * 1024
COLORS = {"spaghetti": "#ff7459", "stringing": "#e6ba66", "zits": "#ac9bff"}


def decode_image(raw: bytes) -> Image.Image:
    if not raw or len(raw) > MAX_UPLOAD:
        raise ValueError("Choose an image smaller than 12 MB.")
    try:
        with Image.open(io.BytesIO(raw)) as source:
            if source.width * source.height > Image.MAX_IMAGE_PIXELS:
                raise ValueError("Image must be smaller than 20 megapixels.")
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.thumbnail((1920, 1920))
            return image.copy()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise ValueError("This file is not a supported image. Use JPEG, PNG, or WebP.") from error


def jpeg(image: Image.Image) -> bytes:
    output = io.BytesIO()
    image.save(output, "JPEG", quality=86)
    return output.getvalue()


class Detector:
    def __init__(self):
        self.model = None
        self.lock = threading.Lock()
        self.status = "not_loaded"
        self.error = None
        self.names = []
        self.specialist = SpaghettiDetector()
        self.checkpoint, self.checksum, self.checkpoint_version = MODEL, MODEL_SHA256, "base"

    def load(self):
        if self.model is not None:
            return
        self.status = "loading"
        if not self.checkpoint.exists():
            self.status = "missing"
            self.error = "Model is missing. Run ./setup.sh to download the pinned checkpoint."
            raise RuntimeError(self.error)
        if hashlib.sha256(self.checkpoint.read_bytes()).hexdigest() != self.checksum:
            self.status = "error"
            self.error = "Model checksum mismatch. Remove models/failure-detector.pt and run ./setup.sh."
            raise RuntimeError(self.error)
        os.environ.setdefault("YOLO_CONFIG_DIR", str(DATA / "ultralytics"))
        os.environ.setdefault("MPLCONFIGDIR", str(DATA / "matplotlib"))
        from ultralytics import YOLO
        from ultralytics.utils import SETTINGS

        SETTINGS.update({"sync": False, "analytics": False}) if "analytics" in SETTINGS else SETTINGS.update({"sync": False})
        checkpoint = self.checkpoint
        if os.environ.get("PRINTWATCH_RUNTIME") == "ncnn":
            if self.checkpoint != MODEL:
                raise RuntimeError("Custom checkpoints need PyTorch runtime. Remove PRINTWATCH_RUNTIME=ncnn before activation.")
            checkpoint = MODEL.with_name("failure-detector_ncnn_model")
            if not checkpoint.is_dir():
                raise RuntimeError("NCNN export is missing. Run .venv/bin/python scripts/export_pi.py on the Pi first.")
        self.model = YOLO(str(checkpoint), task="detect")
        self.names = list(self.model.names.values())
        if set(self.names) != {"spaghetti", "stringing", "zits"}:
            self.model = None
            raise RuntimeError("Checkpoint classes do not match the expected print failure classes.")
        self.status = "ready"
        self.error = None

    def select_checkpoint(self, path, checksum, version, settings):
        """Atomically load and smoke-check a trusted local candidate; restore on failure."""
        with self.lock:
            previous = (self.checkpoint,self.checksum,self.checkpoint_version,self.model,self.status,self.error,self.names)
            try:
                self.checkpoint,self.checksum,self.checkpoint_version = Path(path),checksum,version
                self.model = None
                self.load()
                self.model.predict(Image.new("RGB",(64,64)),imgsz=320,device=settings.device,conf=.95,verbose=False,save=False)
            except Exception:
                self.checkpoint,self.checksum,self.checkpoint_version,self.model,self.status,self.error,self.names = previous
                raise

    def warm(self, settings: DetectionConfig | None = None):
        try:
            with self.lock:
                self.load()
                if settings is None or settings.engine == "ensemble":
                    self.specialist.load()
                self.status, self.error = "ready", None
        except Exception as error:
            self.status = "error" if self.status != "missing" else "missing"
            self.error = str(error)

    def predict(self, image: Image.Image, settings: DetectionConfig):
        start = time.perf_counter()
        width, height = image.size
        crop = image
        offset_x = offset_y = 0
        roi = settings.roi
        if roi:
            x1, y1, x2, y2 = [round(v * (width if i % 2 == 0 else height)) for i, v in enumerate(roi)]
            crop = image.crop((x1, y1, x2, y2))
            offset_x, offset_y = x1, y1
        with self.lock:
            self.load()
            raw = []
            views = inspection_views(crop.size, settings.tiled)
            for view, bounds in views:
                tile = crop if view == "full" else crop.crop(bounds)
                result = self.model.predict(tile, conf=settings.confidence, imgsz=settings.image_size,
                                            device=settings.device, verbose=False, save=False, max_det=50)[0]
                found = []
                for box in result.boxes:
                    confidence = float(box.conf[0].cpu())
                    if confidence < settings.confidence:
                        continue
                    found.append({"class": result.names[int(box.cls[0].cpu())], "confidence": round(confidence, 4),
                                  "box": box.xyxy[0].cpu().tolist(), "model": "yolo", "view": view})
                if settings.engine == "ensemble":
                    found.extend(self.specialist.predict(tile, settings.obico_confidence, view))
                for detection in found:
                    detection["box"] = [round(v + (offset_x + bounds[0] if i % 2 == 0 else offset_y + bounds[1]), 1)
                                        for i, v in enumerate(detection["box"])]
                raw.extend(found)
            detections = consolidate(raw, settings)
        annotated = image.copy()
        draw = ImageDraw.Draw(annotated)
        font = ImageFont.load_default(size=max(13, width // 65))
        if roi:
            draw.rectangle((x1, y1, x2, y2), outline="#8cae9b", width=2)
        for detection in detections:
            color = COLORS.get(detection["class"], "#ffffff")
            box = detection["box"]
            draw.rectangle(box, outline=color, width=max(2, width // 400))
            qualifier = "2 models" if len(detection["models"]) == 2 else detection["models"][0]
            state = detection["assessment"].replace("_", " ")
            label = f'{detection["class"]} {detection["confidence"]:.0%} · {qualifier} · {state}'
            text_box = draw.textbbox((0, 0), label, font=font)
            text_width, text_height = text_box[2], text_box[3] + 8
            left, top = max(0, min(box[0], width - text_width - 12)), max(0, box[1] - text_height)
            draw.rectangle((left, top, left + text_width + 12, top + text_height), fill=color)
            draw.text((left + 6, top + 1), label, font=font, fill="#151a19")
        scores = {name: max((d["confidence"] for d in detections if d["class"] == name), default=0) for name in COLORS}
        return {"detections": detections, "scores": scores, "inference_ms": round((time.perf_counter() - start) * 1000),
                "width": width, "height": height, "count": len(detections), "engine": settings.engine,
                "views": len(views), "stage": settings.stage,
                "advisory_count": sum(d["assessment"] == "advisory" for d in detections),
                "possible_failure_count": sum(d["alert_eligible"] for d in detections),
                "unconfirmed_count": sum(d["assessment"] == "unconfirmed" for d in detections)}, jpeg(annotated)

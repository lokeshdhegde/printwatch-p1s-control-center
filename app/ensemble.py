"""Independent local model adapters and conservative evidence merging.

Scores from different networks are kept separate; they are never averaged into
an invented probability. Crops are views of one model, not independent votes.
"""
from __future__ import annotations

import hashlib
import math

import numpy as np
from PIL import Image

from app.config import OBICO_MODEL, OBICO_SHA256


def inspection_views(size, tiled=True):
    width, height = size
    views = [("full", (0, 0, width, height))]
    if tiled and min(size) >= 320:
        # Overlap retains context on tile boundaries and enlarges thin filament.
        tw, th = round(width * .65), round(height * .65)
        views.extend((f"tile-{i}", (x, y, x + tw, y + th))
                     for i, (x, y) in enumerate(((0, 0), (width-tw, 0), (0, height-th), (width-tw, height-th))))
    # A wide screenshot or a chamber view compresses a small tangle in the
    # full-frame network input. Square views retain its shape and resolution.
    # Include small uploads too; the previous 320px minimum skipped both of
    # the user's supplied failure screenshots entirely.
    short, long = min(size), max(size)
    if tiled and short >= 128 and long / short >= 1.25:
        count = min(5, math.ceil((long-short) / (short*.6)) + 1)
        for i in range(count):
            start = round(i * (long-short) / (count-1))
            bounds = (start, 0, start+short, short) if width >= height else (0, start, short, start+short)
            views.append((f"square-{i}", bounds))
    return views


def overlap(a, b):
    intersection = max(0, min(a[2], b[2])-max(a[0], b[0])) * max(0, min(a[3], b[3])-max(a[1], b[1]))
    aa, ab = max(0, a[2]-a[0])*max(0, a[3]-a[1]), max(0, b[2]-b[0])*max(0, b[3]-b[1])
    return intersection / max(aa + ab - intersection, 1e-9)


def related(a, b):
    # Containment handles a model that outlines the tangle vs one that includes
    # the attached part. Still require substantial common area.
    intersection = max(0, min(a[2], b[2])-max(a[0], b[0])) * max(0, min(a[3], b[3])-max(a[1], b[1]))
    small = min((a[2]-a[0])*(a[3]-a[1]), (b[2]-b[0])*(b[3]-b[1]))
    return overlap(a, b) >= .2 or intersection / max(small, 1e-9) >= .55


def consolidate(raw, settings):
    """NMS within each model, then annotate independent spatial agreement."""
    kept = []
    for item in sorted(raw, key=lambda d: d["confidence"], reverse=True):
        if any(d["model"] == item["model"] and d["class"] == item["class"] and overlap(d["box"], item["box"]) > .45 for d in kept):
            continue
        kept.append(item)
    output = []
    used = set()
    for index, item in enumerate(kept):
        if index in used:
            continue
        used.add(index)
        matches = [(i, d) for i, d in enumerate(kept) if i != index and i not in used and d["model"] != item["model"]
                   and related(item["box"], d["box"]) and "spaghetti" in (item["class"], d["class"])]
        sources = [item] + [d for _, d in matches]
        used.update(i for i, _ in matches)
        models = sorted({d["model"] for d in sources})
        # Obico is specifically a spaghetti detector. If it overlaps a YOLO
        # stringing box, retain both labels in the evidence, with a possible
        # spaghetti alert; this does not qualify as agreement for auto-pause.
        name = "spaghetti" if any(d["class"] == "spaghetti" for d in sources) else item["class"]
        agreement = len(models) == 2 and all(d["class"] == "spaghetti" for d in sources)
        independent = len(models) == 2
        yolo = max((d["confidence"] for d in sources if d["model"] == "yolo"), default=0)
        obico = max((d["confidence"] for d in sources if d["model"] == "obico"), default=0)
        # Each network has its own threshold. An unsupported YOLO finding stays
        # visible as a candidate rather than being labelled a failed print.
        alert = name == "spaghetti" and (settings.engine == "yolo" or independent or obico >= settings.obico_confidence)
        guarded = settings.first_layer_guard and settings.stage != "later"
        eligible = not guarded and (not settings.require_agreement or settings.engine == "yolo" or agreement)
        # Pause confidence always uses the YOLO score in ensemble agreement mode.
        pause_score = yolo if settings.engine == "ensemble" and settings.require_agreement else max(yolo, obico)
        output.append({"class": name, "confidence": round(item["confidence"], 4), "box": item["box"], "models": models,
                       "evidence": [{k: d[k] for k in ("model", "view", "class", "confidence")} for d in sources],
                       "agreement": agreement, "alert_eligible": alert, "pause_eligible": eligible,
                       "pause_confidence": round(pause_score, 4),
                       "assessment": "possible_failure" if alert else "advisory" if name != "spaghetti" else "unconfirmed",
                       "reason": "Early/unknown layer: alert only; automatic pause is blocked." if guarded else
                                 "Both models locate spaghetti here." if agreement else
                                 "Independent models locate a possible defect here." if independent else
                                 "Spaghetti specialist finding; awaiting temporal confirmation." if obico else
                                 "Single model finding; inspect before treating it as failure."})
    return output[:100]


class SpaghettiDetector:
    def __init__(self):
        self.session = None
        self.status = "not_loaded"
        self.error = None

    def load(self):
        if self.session is not None:
            return
        if not OBICO_MODEL.is_file():
            self.status = "missing"
            self.error = "Spaghetti specialist is missing. Run ./setup.sh, or select Fast YOLO in Settings."
            raise RuntimeError(self.error)
        with OBICO_MODEL.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        if digest != OBICO_SHA256:
            self.status = "error"
            self.error = "Spaghetti specialist checksum mismatch. Run scripts/download_model.py to reinstall it."
            raise RuntimeError(self.error)
        self.status = "loading"
        import onnxruntime as ort
        ort.disable_telemetry_events()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.log_severity_level = 3
        self.session = ort.InferenceSession(str(OBICO_MODEL), sess_options=options, providers=["CPUExecutionProvider"])
        if self.session.get_inputs()[0].shape != [1, 3, 416, 416]:
            raise RuntimeError("Unexpected spaghetti specialist input shape.")
        self.status, self.error = "ready", None

    def predict(self, image: Image.Image, threshold: float, view: str):
        import cv2
        self.load()
        rgb = cv2.resize(np.asarray(image.convert("RGB")), (416, 416), interpolation=cv2.INTER_LINEAR)
        tensor = np.ascontiguousarray(rgb.transpose(2, 0, 1)[None], dtype=np.float32) / 255
        boxes, scores = self.session.run(None, {self.session.get_inputs()[0].name: tensor})
        boxes, scores = boxes[0, :, 0, :], scores[0, :, 0]
        if not np.isfinite(boxes).all() or not np.isfinite(scores).all():
            raise RuntimeError("Spaghetti specialist returned invalid predictions.")
        result = []
        for box, score in zip(boxes, scores):
            if score < threshold:
                continue
            xyxy = np.clip(box, 0, 1) * [image.width, image.height, image.width, image.height]
            if xyxy[2] <= xyxy[0] or xyxy[3] <= xyxy[1]:
                continue
            result.append({"class": "spaghetti", "confidence": round(float(score), 4), "box": xyxy.round(1).tolist(),
                           "model": "obico", "view": view})
        return result

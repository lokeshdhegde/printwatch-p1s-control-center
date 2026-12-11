"""Pure temporal policy. A test image never passes through this policy."""
from __future__ import annotations

from app.config import DetectionConfig
from app.ensemble import related


def live_stage(printer: dict) -> str:
    layer = printer.get("layer") if printer.get("layer_fresh") and printer.get("fresh") and printer.get("state") == "RUNNING" else None
    if isinstance(layer, (int, float)) and not isinstance(layer, bool):
        if 0 <= layer <= 3:
            return "first_layer"
        if layer > 3:
            return "later"
    return "unknown"


class PausePolicy:
    def __init__(self):
        self.reset(0)

    def reset(self, now: float):
        self.started = now
        self.streak = 0
        self.first_hit: float | None = None
        self.last_frame: float | None = None
        self.last_class: str | None = None
        self.last_box = None
        self.latched = False

    def clear_streak(self):
        self.streak = 0
        self.first_hit = None
        self.last_class = None
        self.last_box = None

    def evaluate(self, detections: list[dict], now: float, settings: DetectionConfig) -> dict:
        gap_limit = max(10, settings.interval_seconds * 3)
        if self.last_frame is not None and now - self.last_frame > gap_limit:
            self.clear_streak()
        self.last_frame = now
        early_blocked = settings.first_layer_guard and settings.stage != "later"
        candidates = [d for d in detections if d["class"] in settings.pause_classes and d.get("pause_eligible", True)
                      and d.get("pause_confidence", d["confidence"]) >= settings.pause_confidence
                      and not early_blocked]
        top = max(candidates, key=lambda d: d.get("pause_confidence", d["confidence"]), default=None)
        warming = now - self.started < settings.warmup_seconds
        if not top or warming:
            self.clear_streak()
        else:
            if top["class"] != self.last_class or (self.last_box and top.get("box") and not related(self.last_box, top["box"])):
                self.clear_streak()
            self.last_class = top["class"]
            self.last_box = top.get("box")
            if self.first_hit is None:
                self.first_hit = now
            self.streak += 1
        duration = now - self.first_hit if self.first_hit is not None else 0
        confirmed = bool(not warming and top and self.streak >= settings.consecutive_frames and duration >= settings.minimum_seconds)
        return {
            "confirmed": confirmed,
            "class": top["class"] if top else None,
            "streak": self.streak,
            "required": settings.consecutive_frames,
            "duration_seconds": round(duration, 1),
            "minimum_seconds": settings.minimum_seconds,
            "warming_up": warming,
            "warmup_remaining": round(max(0, settings.warmup_seconds - (now - self.started)), 1),
            "latched": self.latched,
            "stage": settings.stage,
            "pause_blocked": early_blocked,
            "guard_note": "Layers 1–3: alerts only. Automatic pause is blocked." if early_blocked and settings.stage == "first_layer" else
                          "Layer unknown: alerts only. Automatic pause needs a fresh layer above 3." if early_blocked else None,
        }

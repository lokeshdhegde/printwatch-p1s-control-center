"""Shared, causal video/live review. This module cannot send printer commands."""
from __future__ import annotations

from collections import deque

from PIL import Image, ImageDraw, ImageFont

from app.detector import jpeg
from app.ensemble import related


class TemporalReview:
    def __init__(self):
        self.frames = deque(maxlen=5)

    def reset(self):
        self.frames.clear()

    def evaluate(self, result, now, interval):
        if self.frames and now - self.frames[-1][0] > max(5, interval * 3):
            self.reset()
        candidates = [d for d in result["detections"] if d.get("alert_eligible", d["class"] == "spaghetti")]
        self.frames.append((now, candidates))
        best_hits, best_duration = 0, 0
        for candidate in candidates:
            hits = [t for t, detections in self.frames if any(d["class"] == candidate["class"] and
                    (not d.get("box") or not candidate.get("box") or related(d["box"], candidate["box"])) for d in detections)]
            duration = now - hits[0] if hits else 0
            if (len(hits), duration) > (best_hits, best_duration):
                best_hits, best_duration = len(hits), duration
        # Require at least two sample intervals. A fixed 1 s floor would make
        # confirmation impossible in a five-frame window sampled at 5 fps.
        sustained = best_hits >= 3 and best_duration + 1e-6 >= min(2, interval * 2)
        state = "sustained" if sustained else "checking" if candidates else "advisory" if result["count"] else "clear"
        return {"state": state, "sustained": sustained, "hits": best_hits, "window": 5, "required": 3,
                "duration_seconds": round(best_duration, 2),
                "message": "Sustained possible failure. Inspect the print." if sustained else
                           "Possible failure; gathering evidence across frames." if candidates else
                           "Advisory or unconfirmed finding; no failure alert." if result["count"] else
                           "No target defect detected in this frame."}


def annotate_review(raw: bytes, review: dict):
    import io
    image = Image.open(io.BytesIO(raw)).convert("RGB")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=max(12, image.width // 85))
    color = "#ff7459" if review["sustained"] else "#e6ba66" if review["state"] in {"checking", "advisory"} else "#9fd7b1"
    text = {"sustained": "SUSTAINED POSSIBLE FAILURE", "checking": "CHECKING · NOT YET SUSTAINED",
            "advisory": "ADVISORY / UNCONFIRMED", "clear": "NO TARGET DEFECT DETECTED"}[review["state"]]
    if review["hits"]:
        text += f' · {review["hits"]}/5 frames'
    bounds = draw.textbbox((8, 6), text, font=font)
    draw.rectangle((0, 0, min(image.width, bounds[2] + 12), bounds[3] + 8), fill="#101913")
    draw.text((8, 6), text, fill=color, font=font)
    return jpeg(image)

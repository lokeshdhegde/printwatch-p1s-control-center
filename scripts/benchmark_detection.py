#!/usr/bin/env python3
"""Repeatable comparison, with sample results and limits rather than accuracy claims."""
import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("YOLO_CONFIG_DIR", str(ROOT / "data/ultralytics"))
os.environ.setdefault("MPLCONFIGDIR", str(ROOT / "data/matplotlib"))

from PIL import Image
from app.config import DetectionConfig
from app.detector import Detector
from app.review import TemporalReview


def metrics(rows, key):
    tp = sum(r[key] and r["failure"] for r in rows)
    fp = sum(r[key] and not r["failure"] for r in rows)
    tn = sum(not r[key] and not r["failure"] for r in rows)
    fn = sum(not r[key] and r["failure"] for r in rows)
    return {"tp": tp, "fp": fp, "tn": tn, "fn": fn,
            "precision": round(tp/max(1,tp+fp), 3), "recall": round(tp/max(1,tp+fn), 3)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--split", choices=["valid", "test"], default="test")
    parser.add_argument("--clip", type=Path)
    parser.add_argument("--clip-is-annotated", action="store_true")
    parser.add_argument("--fps", type=float, default=2)
    parser.add_argument("--output", type=Path, default=ROOT / "data/research/detection-benchmark.json")
    args = parser.parse_args()
    detector = Detector()
    detector.warm()
    baseline = DetectionConfig(engine="yolo", tiled=False)
    enhanced = DetectionConfig(engine="ensemble", tiled=True)
    report = {"baseline": baseline.model_dump(), "enhanced": enhanced.model_dump(),
              "limits": ["Small diagnostic comparison, not a deployment accuracy estimate.",
                         "Public model training overlap with this internet dataset is unknown.",
                         "Binary image labels do not supply defect boxes or first-layer labels.",
                         "Video has no human-labelled failure onset; sustained alerts need inspection."]}
    rows = []
    if args.dataset:
        for path in sorted((args.dataset / args.split).rglob("*.jpg")):
            with Image.open(path) as source:
                image = source.convert("RGB")
                image.thumbnail((1280,1280))
            old, _ = detector.predict(image, baseline)
            new, _ = detector.predict(image, enhanced)
            rows.append({"file": str(path.relative_to(args.dataset)), "failure": path.parent.name == "failure",
                         "baseline": bool(old["count"]), "enhanced": bool(new["possible_failure_count"]),
                         "baseline_count": old["count"], "enhanced_count": new["count"],
                         "baseline_ms": old["inference_ms"], "enhanced_ms": new["inference_ms"]})
        report["dataset"] = {"source": "bshaurya/3d-printing-success-failure-dataset-finetuned, version 1",
                             "split": args.split, "n": len(rows), "baseline": metrics(rows, "baseline"),
                             "enhanced": metrics(rows, "enhanced"), "cases": rows}
    if args.clip:
        import cv2
        capture = cv2.VideoCapture(str(args.clip))
        if not capture.isOpened():
            raise RuntimeError("Cannot open comparison clip.")
        fps = capture.get(cv2.CAP_PROP_FPS)
        interval = 1 / min(fps, args.fps)
        next_sample = 0
        review = TemporalReview()
        frames, index = [], 0
        while True:
            ok, bgr = capture.read()
            if not ok:
                break
            if index / fps + 1e-6 >= next_sample:
                next_sample += interval
                image = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
                image.thumbnail((1280,1280))
                old, _ = detector.predict(image, baseline)
                new, _ = detector.predict(image, enhanced)
                decision = review.evaluate(new, index / fps, interval)
                frames.append({"time_seconds": round(index/fps,3), "baseline_count": old["count"],
                               "enhanced_count": new["count"], "possible_failures": new["possible_failure_count"],
                               "review": decision, "detections": new["detections"], "inference_ms": new["inference_ms"]})
            index += 1
        capture.release()
        report["clip"] = {"name": args.clip.name, "source_is_annotated_review": args.clip_is_annotated,
                          "frames": len(frames), "baseline_positive_frames": sum(f["baseline_count"]>0 for f in frames),
                          "enhanced_possible_failure_frames": sum(f["possible_failures"]>0 for f in frames),
                          "sustained_alert_frames": sum(f["review"]["sustained"] for f in frames),
                          "first_sustained_seconds": next((f["time_seconds"] for f in frames if f["review"]["sustained"]), None),
                          "median_inference_ms": statistics.median(f["inference_ms"] for f in frames), "cases": frames}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2))
    print(json.dumps({k:{a:b for a,b in v.items() if a!='cases'} for k,v in report.items() if k in {"clip","dataset"}},indent=2))
    print(f"Full report: {args.output}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Optional NCNN export, run on the destination Pi. Not needed for Mac use."""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import DATA
os.environ.setdefault("YOLO_CONFIG_DIR", str(DATA / "ultralytics"))
from app.detector import Detector

parser = argparse.ArgumentParser()
parser.add_argument("--size", type=int, choices=[320,416,640], default=320)
args = parser.parse_args()
detector = Detector()
detector.load()
path = detector.model.export(format="ncnn", imgsz=args.size)
print(f"Exported to {path}. See docs/RASPBERRY_PI.md to select this runtime.")

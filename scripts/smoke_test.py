#!/usr/bin/env python3
"""Real checkpoint + HTTP API + live inference smoke test; no printer connection."""
import io
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    with tempfile.TemporaryDirectory(prefix="printwatch-smoke-") as directory:
        os.environ["PRINTWATCH_DATA"] = directory
        os.environ["PRINTWATCH_CREDENTIAL_BACKEND"] = "file"
        from fastapi.testclient import TestClient
        from PIL import Image
        from app.main import app

        raw = io.BytesIO()
        Image.new("RGB", (640, 480), (90, 90, 90)).save(raw, "PNG")
        payload = raw.getvalue()
        headers = {"X-Printwatch-Request": "1"}
        with TestClient(app) as client:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                state = client.get("/api/state").json()
                if state["model"]["status"] == "ready":
                    break
                if state["model"]["error"]:
                    raise RuntimeError(state["model"]["error"])
                time.sleep(.1)
            assert state["model"]["status"] == "ready", state["model"]
            result = client.post("/api/test-image", headers=headers, files={"file": ("neutral.png", payload, "image/png")})
            assert result.status_code == 200, result.text
            result = result.json()
            assert result["printer_actions"] is False
            assert client.get(result["image_url"]).status_code == 200
            settings = state["settings"]
            settings["camera"]["kind"] = "browser"
            settings["detection"]["interval_seconds"] = .5
            assert client.put("/api/settings", headers=headers, json=settings).status_code == 200
            assert client.post("/api/monitor/start", headers=headers).status_code == 200
            assert client.post("/api/camera/frame", headers=headers, files={"file": ("frame.png", payload, "image/png")}).status_code == 200
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                state = client.get("/api/state").json()
                if state["monitor"]["frame_count"]:
                    break
                time.sleep(.1)
            assert state["monitor"]["frame_count"] == 1, state["monitor"]
            time.sleep(.7)
            assert client.get("/api/state").json()["monitor"]["frame_count"] == 1, "An unchanged camera frame was analyzed twice"
            assert client.get("/api/frame.jpg").status_code == 200
            assert client.post("/api/monitor/arm", headers=headers).status_code == 400, "Cannot arm without a printer"
            assert not state["monitor"]["armed"]
            assert client.post("/api/monitor/stop", headers=headers).status_code == 200
            clip = Path(__file__).resolve().parents[1] / "tests/fixtures/video-installation-check.mp4"
            response = client.post("/api/videos/upload", headers=headers,
                files={"file": (clip.name, clip.read_bytes(), "video/mp4")}, data={"sample_fps": "2"})
            assert response.status_code == 202, response.text
            job_id = response.json()["id"]
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                video = client.get(f"/api/videos/{job_id}").json()
                if video["status"] in {"completed", "failed"}:
                    break
                time.sleep(.1)
            assert video["status"] == "completed", video
            assert video["frames_checked"] == 6
            assert video["printer_actions"] is False
            assert client.get(video["video_url"]).status_code == 200
            import cv2
            capture = cv2.VideoCapture(str(app.state.monitor.videos.root / job_id / "annotated.mp4"))
            assert capture.isOpened() and capture.get(cv2.CAP_PROP_FRAME_COUNT) == 6
            capture.release()
            print(json.dumps({"status": "passed", "real_model_classes": state["model"]["classes"],
                              "image_detections": result["count"], "image_inference_ms": result["inference_ms"],
                              "live_frame_count": state["monitor"]["frame_count"], "video_frames_checked": video["frames_checked"],
                              "video_positive_frames": video["positive_frames"], "annotated_mp4_verified": True,
                              "printer_commands_sent": 0}, indent=2))


if __name__ == "__main__":
    main()

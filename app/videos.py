"""Video/stream inspection jobs. No printer commands or pause-policy calls."""
from __future__ import annotations

import fcntl
import json
import math
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

from PIL import Image, ImageOps

from app import config
from app.camera import Camera
from app.config import CameraConfig, DetectionConfig, PrinterConfig
from app.review import TemporalReview, annotate_review

MAX_VIDEO_BYTES = 200 * 1024 * 1024
MAX_VIDEO_SECONDS = 600
MAX_SAMPLES = 3000
KEEP_JOBS = 5
TERMINAL = {"completed", "cancelled", "failed", "interrupted"}
SUFFIXES = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm"}


def is_video_header(header: bytes):
    return (len(header) >= 12 and (header[4:8] == b"ftyp" or
            (header[:4] == b"RIFF" and header[8:12] == b"AVI ") or header[:4] == b"\x1aE\xdf\xa3"))


class Encoder:
    def __init__(self, path: Path, fps: float, size):
        self.process = None
        self.writer = None
        executable = shutil.which("ffmpeg")
        if executable:
            self.process = subprocess.Popen([executable, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-f", "image2pipe", "-vcodec", "mjpeg", "-framerate", str(fps), "-i", "pipe:0", "-an",
                "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264", "-preset", "veryfast",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path)],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            import cv2
            self.writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"avc1"), fps, size)
            if not self.writer.isOpened():
                self.writer.release()
                raise RuntimeError("MP4 export needs an H.264 encoder. Install FFmpeg and restart the app.")

    def write(self, raw):
        if self.process:
            try:
                self.process.stdin.write(raw)
            except (BrokenPipeError, OSError):
                raise RuntimeError("The MP4 encoder stopped. Check that FFmpeg supports H.264.") from None
        else:
            import cv2
            import numpy as np
            self.writer.write(cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR))

    def close(self):
        if self.process:
            try:
                self.process.stdin.close()
                if self.process.wait(timeout=30) != 0:
                    raise RuntimeError("MP4 encoding failed. Try a shorter clip or install FFmpeg.")
            except (BrokenPipeError, subprocess.TimeoutExpired):
                self.process.kill()
                self.process.wait()
                raise RuntimeError("MP4 encoding did not finish.") from None
            finally:
                self.process = None
        if self.writer:
            self.writer.release()
            self.writer = None


class VideoJobs:
    def __init__(self, detector, store, capture=None):
        self.detector, self.store = detector, store
        self.capture = capture
        self.root = config.DATA / "videos"
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        self.jobs = {}
        self.thread = None
        self.current = None
        self.stop_event = threading.Event()
        self.lease = None
        recover = self._acquire_lease()
        for path in self.root.glob("*/result.json"):
            try:
                job = json.loads(path.read_text())
                if job["id"] != path.parent.name:
                    continue
                if job["status"] not in TERMINAL and recover:
                    job.update(status="interrupted", error="App restarted before this analysis finished.", video_url=None)
                    (path.parent / "input.video").unlink(missing_ok=True)
                    (path.parent / "partial.mp4").unlink(missing_ok=True)
                    self._persist(job)
                self.jobs[job["id"]] = job
            except (ValueError, KeyError, OSError):
                continue
        self._release_lease()

    def _acquire_lease(self):
        lease = (self.root / "active.lock").open("a+b")
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lease.close()
            return False
        self.lease = lease
        return True

    def _release_lease(self):
        if self.lease:
            fcntl.flock(self.lease, fcntl.LOCK_UN)
            self.lease.close()
            self.lease = None

    @property
    def active(self):
        with self.lock:
            return self.lease is not None

    def reserve(self, source: str, name: str, settings: DetectionConfig, sample_fps: float, duration=MAX_VIDEO_SECONDS):
        with self.lock:
            if self.active:
                raise ValueError("One video test is already active. Stop it before starting another.")
            if self.detector.status != "ready":
                raise ValueError("Wait for the detection model to become ready.")
            if not .5 <= sample_fps <= 5:
                raise ValueError("Choose a sampling rate between 0.5 and 5 frames per second.")
            if not self._acquire_lease():
                raise ValueError("Another app instance is already running a video test in this data directory.")
            job_id = uuid.uuid4().hex
            directory = self.root / job_id
            directory.mkdir(mode=0o700)
            job = {"id": job_id, "source": source, "name": name[:160], "status": "uploading" if source == "file" else "queued",
                   "created_at": time.time(), "sample_fps": sample_fps, "duration_seconds": None,
                   "limit_seconds": duration, "processed_seconds": 0, "frames_checked": 0, "positive_frames": 0,
                   "detection_count": 0, "class_counts": {name: 0 for name in ("spaghetti", "stringing", "zits")},
                   "peak_scores": {name: 0 for name in ("spaghetti", "stringing", "zits")}, "frames": [],
                   "confidence": settings.confidence, "roi": settings.roi, "printer_actions": False,
                   "engine": settings.engine, "tiled": settings.tiled, "stage": settings.stage,
                   "obico_confidence": settings.obico_confidence, "confirmed_frames": 0,
                   "video_url": None, "preview_url": None, "error": None, "warning": None}
            self.jobs[job_id] = job
            self.current = job_id
            self.stop_event = threading.Event()
            self._persist(job)
            self._prune()
            return job_id

    def _persist(self, job):
        path = self.root / job["id"] / "result.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(job))
        temporary.replace(path)

    def _prune(self):
        old = sorted(self.jobs.values(), key=lambda j: j["created_at"], reverse=True)[KEEP_JOBS:]
        for job in old:
            if job["status"] in TERMINAL:
                shutil.rmtree(self.root / job["id"], ignore_errors=True)
                self.jobs.pop(job["id"], None)

    def fail_upload(self, job_id, message):
        with self.lock:
            job = self.jobs[job_id]
            job.update(status="failed", error=message)
            (self.root / job_id / "input.video").unlink(missing_ok=True)
            self._persist(job)
            self._release_lease()

    def start(self, job_id, settings, stream_url=None):
        with self.lock:
            self.thread = threading.Thread(target=self._run, args=(job_id, settings.model_copy(deep=True), stream_url),
                                           name="printwatch-video", daemon=True)
            self.thread.start()

    def public(self, job_id):
        with self.lock:
            if job_id not in self.jobs:
                raise KeyError(job_id)
            job = self.jobs[job_id]
            return {**{key: value for key, value in job.items() if key != "frames"},
                    "timeline": [{k: frame[k] for k in ("time_seconds", "playback_time_seconds", "count", "scores", "review") if k in frame} for frame in job["frames"]],
                    "result_url": f"/api/videos/{job_id}/result"}

    def recent(self):
        with self.lock:
            return [{key: job[key] for key in ("id", "name", "status", "created_at", "source", "frames_checked")}
                    for job in sorted(self.jobs.values(), key=lambda j: j["created_at"], reverse=True)[:KEEP_JOBS]]

    def stop(self, job_id):
        with self.lock:
            if job_id != self.current or self.jobs[job_id]["status"] in TERMINAL:
                return self.public(job_id)
            self.stop_event.set()
            return self.public(job_id)

    def _samples_file(self, job, path):
        import cv2
        capture = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
        try:
            if not capture.isOpened():
                raise ValueError("Cannot decode this video. Try an MP4 with H.264 video.")
            fps, count = capture.get(cv2.CAP_PROP_FPS), capture.get(cv2.CAP_PROP_FRAME_COUNT)
            if not math.isfinite(fps) or not 0 < fps <= 240 or not math.isfinite(count) or count <= 0:
                raise ValueError("Video timing is unavailable. Convert this clip to a standard MP4 and try again.")
            duration = count / fps
            if duration > MAX_VIDEO_SECONDS + .1:
                raise ValueError("Choose a video no longer than 10 minutes.")
            width, height = capture.get(cv2.CAP_PROP_FRAME_WIDTH), capture.get(cv2.CAP_PROP_FRAME_HEIGHT)
            if not 0 < width * height <= 16_000_000:
                raise ValueError("Video resolution must be at most 16 megapixels.")
            with self.lock:
                job.update(duration_seconds=round(duration, 3), source_fps=round(fps, 3), output_fps=min(fps, job["sample_fps"]))
            frame_index, next_sample = 0, 0.0
            while not self.stop_event.is_set():
                ok, frame = capture.read()
                if not ok:
                    if frame_index < count - max(2, fps / 2):
                        raise ValueError("The video ended unexpectedly. Try a complete, uncorrupted clip.")
                    break
                timestamp = frame_index / fps
                frame_index += 1
                if timestamp >= MAX_VIDEO_SECONDS:
                    break
                if timestamp + 1e-6 < next_sample:
                    continue
                next_sample += 1 / min(fps, job["sample_fps"])
                yield Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)), timestamp
        finally:
            capture.release()

    def _samples_live(self, job, url):
        camera = Camera()
        try:
            camera.start(CameraConfig(kind="stream", url=url), PrinterConfig())
            started = time.monotonic()
            previous, first_frame = -1, False
            while not self.stop_event.is_set():
                now = time.monotonic()
                if now - started >= job["limit_seconds"]:
                    break
                image, sequence, at = camera.latest()
                if image is not None and sequence != previous and now - at < 10:
                    previous, first_frame = sequence, True
                    yield image, now - started
                    self.stop_event.wait(1 / job["sample_fps"])
                else:
                    if (not first_frame and now - started > 15) or (first_frame and now - at > 15):
                        raise ValueError("The stream is not providing fresh frames. Check its direct MJPEG/RTSP URL and network.")
                    self.stop_event.wait(.1)
        finally:
            camera.stop()

    def _run(self, job_id, settings, url):
        job = self.jobs[job_id]
        directory = self.root / job_id
        encoder = None
        shape = None
        review = TemporalReview()
        try:
            with self.lock:
                job["status"] = "running"
                self._persist(job)
            samples = self._samples_file(job, directory / "input.video") if job["source"] == "file" else self._samples_live(job, url)
            try:
                for image, timestamp in samples:
                    if self.stop_event.is_set() or job["frames_checked"] >= MAX_SAMPLES:
                        break
                    image.thumbnail((1280, 1280))
                    if shape is None:
                        shape = image.size
                    elif image.size != shape:
                        image = ImageOps.pad(image, shape)
                    result, annotated = self.detector.predict(image, settings)
                    if self.capture:
                        result["learning_example_id"] = self.capture(image,result,source="video",session=job_id,at=timestamp)
                    result["review"] = review.evaluate(result, timestamp, 1 / job["sample_fps"])
                    annotated = annotate_review(annotated, result["review"])
                    if encoder is None and not job["warning"]:
                        try:
                            encoder = Encoder(directory / "partial.mp4", job.get("output_fps", job["sample_fps"]), shape)
                        except RuntimeError as error:
                            job["warning"] = str(error) + " Frame preview and JSON results are still available."
                    if encoder:
                        encoder.write(annotated)
                    temporary = directory / "latest.tmp"
                    temporary.write_bytes(annotated)
                    temporary.replace(directory / "latest.jpg")
                    with self.lock:
                        record = {"time_seconds": round(timestamp, 3), "playback_time_seconds": round(job["frames_checked"] / job.get("output_fps", job["sample_fps"]), 3), **result}
                        job["frames"].append(record)
                        job["frames_checked"] += 1
                        job["positive_frames"] += int(result["count"] > 0)
                        job["confirmed_frames"] += int(result["review"]["sustained"])
                        job["detection_count"] += result["count"]
                        job["processed_seconds"] = round(timestamp, 3)
                        job["preview_url"] = f"/api/videos/{job_id}/preview.jpg"
                        for name in job["class_counts"]:
                            job["class_counts"][name] += sum(d["class"] == name for d in result["detections"])
                            job["peak_scores"][name] = max(job["peak_scores"][name], result["scores"].get(name, 0))
                        if job["frames_checked"] % 20 == 0:
                            self._persist(job)
                    if (directory / "partial.mp4").exists() and (directory / "partial.mp4").stat().st_size > MAX_VIDEO_BYTES:
                        raise ValueError("The annotated video reached the 200 MB export limit. Use a shorter clip.")
                    self.stop_event.wait(.01)
            finally:
                samples.close()
            with self.lock:
                job["status"] = "finalizing"
            if encoder:
                encoder.close()
                encoder = None
                (directory / "partial.mp4").replace(directory / "annotated.mp4")
                job["video_url"] = f"/api/videos/{job_id}/annotated.mp4"
            if not job["frames_checked"]:
                if self.stop_event.is_set():
                    with self.lock:
                        job.update(status="cancelled", stopped_early=True, warning="Stopped before the first frame was analyzed.")
                        self._persist(job)
                    return
                raise ValueError("No video frames were analyzed.")
            with self.lock:
                job["status"] = "cancelled" if self.stop_event.is_set() and job["source"] == "file" else "completed"
                job["stopped_early"] = self.stop_event.is_set()
                job["playback_duration_seconds"] = round(job["frames_checked"] / job.get("output_fps", job["sample_fps"]), 3)
                self._persist(job)
            self.store.add("video", f"Video test: {job['positive_frames']} flagged frames", "Video/stream test only. No printer commands.",
                           (directory / "latest.jpg").read_bytes(), {"video_job_id": job_id, "frames_checked": job["frames_checked"],
                            "positive_frames": job["positive_frames"], "printer_actions": False})
        except Exception as error:
            with self.lock:
                job.update(status="failed", error=str(error) if isinstance(error, (ValueError, RuntimeError)) else "Video analysis failed. Try a standard MP4 or check the stream.")
                self._persist(job)
        finally:
            if encoder:
                try:
                    encoder.close()
                except Exception:
                    pass
            (directory / "input.video").unlink(missing_ok=True)
            (directory / "partial.mp4").unlink(missing_ok=True)
            with self.lock:
                self._release_lease()

    def close(self):
        self.stop_event.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=45)
        if not self.thread or not self.thread.is_alive():
            with self.lock:
                self._release_lease()

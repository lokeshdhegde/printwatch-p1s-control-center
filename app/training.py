"""Versioned local training jobs. Training never receives a printer interface."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from app import config
from app.learning import checked_id, dataset_digest

ACTIVE = {"queued", "training", "evaluating"}


def atomic_json(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2))
    temporary.replace(path)


def quality_gate(baseline, candidate):
    reasons = []
    if candidate["normal_count"] < 4 or candidate["failure_count"] < 4:
        reasons.append("Test split needs at least 4 healthy and 4 failure frames.")
    if candidate["normal_false_positives"]:
        reasons.append("Candidate still flags a healthy test frame.")
    if candidate["failure_recall"] < .7:
        reasons.append("Candidate locates fewer than 70% of the held-out failure frames.")
    if candidate["failure_recall"] < baseline["failure_recall"]:
        reasons.append("Candidate misses more failures than the current detector.")
    if candidate["extra_boxes"] > baseline["extra_boxes"]:
        reasons.append("Candidate adds extra incorrect boxes on the test split.")
    if not (candidate["failure_recall"] > baseline["failure_recall"] or candidate["normal_false_positives"] < baseline["normal_false_positives"] or candidate["extra_boxes"] < baseline["extra_boxes"]):
        reasons.append("No measured improvement over the current detector on these test frames.")
    return {"passed":not reasons, "reasons":reasons or ["Candidate passed this local holdout check. This is not a guarantee on future prints."]}


class TrainingJobs:
    def __init__(self, examples, detector):
        self.examples, self.detector = examples, detector
        self.root = examples.root/"models"
        self.root.mkdir(exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        self.process = None
        self.thread = None
        self.lease = None
        self.current = None
        self.warning = None

    def jobs(self):
        jobs = []
        for path in self.root.glob("*/job.json"):
            try:
                job = json.loads(path.read_text())
                if job["id"] != path.parent.name:
                    continue
                if job["status"] in ACTIVE and not self._locked():
                    job.update(status="interrupted",error="Training was interrupted. The active model was not changed.",can_activate=False)
                    atomic_json(path,job)
                jobs.append(job)
            except (ValueError,KeyError,OSError):
                continue
        return sorted(jobs,key=lambda j:j["created_at"],reverse=True)

    def _locked(self):
        path = config.DATA/"videos"/"active.lock"
        path.parent.mkdir(parents=True,exist_ok=True)
        with path.open("a+b") as file:
            try:
                fcntl.flock(file,fcntl.LOCK_EX|fcntl.LOCK_NB)
                fcntl.flock(file,fcntl.LOCK_UN)
                return False
            except BlockingIOError:
                return True

    @property
    def active(self):
        return any(j["status"] in ACTIVE for j in self.jobs())

    def start(self, profile, settings, *, epochs=10, device="cpu", camera_fingerprint=""):
        with self.lock:
            if self.process and self.process.poll() is None:
                raise ValueError("A training job is already running.")
            path = config.DATA/"videos"/"active.lock"
            path.parent.mkdir(parents=True,exist_ok=True)
            lease = path.open("a+b")
            try:
                fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                lease.close()
                raise ValueError("Another video or training job is using the detector. Wait for it to finish.") from None
            job_id = uuid.uuid4().hex
            directory = self.root/job_id
            directory.mkdir(mode=0o700)
            try:
                manifest = self.examples.snapshot(profile,directory/"dataset")
                job = {"id":job_id,"profile":profile,"created_at":time.time(),"status":"queued",
                       "epochs":epochs,"epoch":0,"device":device,"dataset_digest":manifest["digest"],
                       "settings":settings.model_dump(),"can_activate":False,"error":None,
                       "reference":{"version":self.detector.checkpoint_version,"path":str(self.detector.checkpoint),"sha256":self.detector.checksum},
                       "camera_fingerprint":camera_fingerprint,
                       "group_splits":manifest["groups"],"example_count":len(manifest["examples"]),"printer_actions":False}
                atomic_json(directory/"job.json",job)
                environment = os.environ.copy()
                environment["PRINTWATCH_DATA"] = str(config.DATA)
                environment["PRINTWATCH_TRAIN_LOCK_FD"] = str(lease.fileno())
                with (directory/"training.log").open("wb") as log:
                    self.process = subprocess.Popen([sys.executable,str(config.ROOT/"scripts/train_local.py"),str(directory)],
                        cwd=config.ROOT, env=environment, pass_fds=(lease.fileno(),), start_new_session=True,
                        stdout=log,stderr=subprocess.STDOUT)
                self.lease, self.current = lease, job_id
                self.thread = threading.Thread(target=self._wait,args=(job_id,self.process,lease),daemon=True,name="printwatch-training")
                self.thread.start()
                return job
            except BaseException:
                lease.close()
                raise

    def _wait(self, job_id, process, lease):
        code = process.wait()
        with self.lock:
            path = self.root/job_id/"job.json"
            job = json.loads(path.read_text())
            if job["status"] in ACTIVE:
                cancelled = (path.parent/"cancel").exists()
                job.update(status="cancelled" if cancelled else "failed",can_activate=False,
                           error="Training cancelled; active model unchanged." if cancelled else f"Training stopped (exit {code}). See the local training log.")
                atomic_json(path,job)
            lease.close()
            self.lease = None

    def cancel(self, job_id):
        checked_id(job_id)
        with self.lock:
            if self.current != job_id or not self.process or self.process.poll() is not None:
                raise ValueError("This app instance has no running job to cancel.")
            (self.root/job_id/"cancel").touch()
            self.process.terminate()

    def restore(self, profile, camera_fingerprint=""):
        path = self.examples.root/"active.json"
        if not path.exists():
            return
        try:
            record = json.loads(path.read_text())
            if record["profile"] != profile:
                return
            job = self.get(record["id"])
            checkpoint = self.root/job["id"]/"candidate.pt"
            if job.get("status") != "completed" or job.get("profile") != profile or not job.get("can_activate") or hashlib.sha256(checkpoint.read_bytes()).hexdigest() != job["sha256"]:
                raise ValueError("Active model failed verification.")
            if job.get("camera_fingerprint","") != camera_fingerprint:
                raise ValueError("Camera configuration changed.")
            self.detector.checkpoint, self.detector.checksum = checkpoint, job["sha256"]
            self.detector.checkpoint_version = job["id"]
        except (KeyError,ValueError,OSError):
            self.warning = "Saved custom model could not be verified. Using the original base model."

    def get(self, job_id):
        checked_id(job_id)
        path = self.root/job_id/"job.json"
        if not path.is_file():
            raise ValueError("Training model not found.")
        return json.loads(path.read_text())

    def activate(self, job_id, profile, settings, camera_fingerprint=""):
        if self.active:
            raise ValueError("Wait for training to finish before changing the active model.")
        if job_id == "base":
            previous = (self.detector.checkpoint,self.detector.checksum,self.detector.checkpoint_version)
            self.detector.select_checkpoint(config.MODEL,config.MODEL_SHA256,"base",settings)
            try:
                (self.examples.root/"active.json").unlink(missing_ok=True)
            except OSError:
                self.detector.select_checkpoint(*previous,settings)
                raise RuntimeError("Could not save model selection. Previous detector restored.") from None
            return
        job = self.get(job_id)
        if job["profile"] != profile or job.get("status") != "completed" or not job.get("can_activate"):
            raise ValueError("Only a passing candidate for the current camera profile can be activated.")
        if dataset_digest(self.examples.list(profile,include_pending=False)) != job["dataset_digest"]:
            raise ValueError("Reviewed labels changed after training. Build and check a new candidate first.")
        if job.get("settings") != settings.model_dump() or job.get("camera_fingerprint","") != camera_fingerprint:
            raise ValueError("Camera or detector settings changed after evaluation. Build and check a candidate for the current view and settings.")
        previous = (self.detector.checkpoint,self.detector.checksum,self.detector.checkpoint_version)
        self.detector.select_checkpoint(self.root/job_id/"candidate.pt",job["sha256"],job_id,settings)
        try:
            atomic_json(self.examples.root/"active.json",{"id":job_id,"profile":profile})
        except OSError:
            self.detector.select_checkpoint(*previous,settings)
            raise RuntimeError("Could not save model selection. Previous detector restored.") from None

    def close(self):
        if self.process and self.process.poll() is None:
            self.cancel(self.current)
        if self.thread:
            self.thread.join(timeout=15)

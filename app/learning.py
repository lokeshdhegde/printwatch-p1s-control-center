"""Local, human-reviewed training examples. Predictions are never training labels."""
from __future__ import annotations

import hashlib
import itertools
import json
import re
import shutil
import sqlite3
import threading
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Literal

from PIL import Image
from pydantic import BaseModel, Field, model_validator

from app import config
from app.detector import jpeg

CLASSES = ["spaghetti", "stringing", "zits"]
MAX_SAMPLES = 500
MAX_BYTES = 250 * 1024 * 1024


def checked_id(value):
    if not re.fullmatch(r"[a-f0-9]{32}", value):
        raise ValueError("Example or model not found.")
    return value


class Box(BaseModel):
    name: Literal["spaghetti", "stringing", "zits"] = "spaghetti"
    box: list[float] = Field(min_length=4, max_length=4)

    @model_validator(mode="after")
    def bounds(self):
        x1,y1,x2,y2 = self.box
        if not all(0 <= n <= 1 for n in self.box) or x2-x1 < .005 or y2-y1 < .005:
            raise ValueError("Draw a positive box inside the image.")
        return self


class Annotation(BaseModel):
    label: Literal["normal", "normal_first_layer", "failure", "ignore"]
    print_group: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9 _.-]*$")
    boxes: list[Box] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def labels(self):
        if self.label == "failure" and not self.boxes:
            raise ValueError("Draw boxes around all visible defects before saving a failure example.")
        if self.label != "failure" and self.boxes:
            raise ValueError("Healthy and ignored frames must not contain defect boxes.")
        return self


def dataset_digest(rows):
    labels = [{k:r[k] for k in ("id", "pixel_hash", "label", "print_group", "boxes", "profile")} for r in sorted(rows, key=lambda r:r["id"])]
    return hashlib.sha256(json.dumps(labels, sort_keys=True).encode()).hexdigest()


def split_groups(rows):
    """Keep whole physical prints together; require useful independent holdouts."""
    if len(rows) < 36:
        raise ValueError("Review at least 36 frames before training.")
    counts = Counter(r["label"] == "failure" for r in rows)
    if min(counts[True], counts[False]) < 10:
        raise ValueError("Need at least 10 healthy frames and 10 boxed failure frames.")
    groups = sorted({r["print_group"] for r in rows})
    def adequate(selected, minimum):
        c = Counter(r["label"] == "failure" for r in rows if r["print_group"] in selected)
        return min(c[True], c[False]) >= minimum
    # Deterministic, bounded search. No frame from a holdout print enters train.
    eligible = [g for g in groups if adequate({g}, 4)]
    for test, val in itertools.permutations(eligible, 2):
        train = set(groups)-{test,val}
        if adequate(train, 4):
            return {g:"test" if g==test else "val" if g==val else "train" for g in groups}
    raise ValueError("Need three separate prints with healthy and failure examples. Validation and test each need at least 4 healthy and 4 failure frames from their own print.")


class LearningStore:
    def __init__(self):
        self.root = config.DATA / "learning"
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        (self.root / "frames").mkdir(exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.root / "examples.sqlite3", check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS examples (id TEXT PRIMARY KEY, created REAL, profile TEXT, pixel_hash TEXT, record TEXT, UNIQUE(profile,pixel_hash))")
        self.db.commit()
        self.last_capture = {}
        self.last_signal = {}
        self.warning = None

    def capture(self, image, result, *, profile, source, session, at=None, interval=10, force=False):
        """Store original pixels, bounded rate/size. Failure guesses remain pending."""
        at = time.monotonic() if at is None else at
        key = (profile, session)
        with self.lock:
            last = self.last_capture.get(key)
            signal = 2 if result.get("possible_failure_count",0) else 1 if result.get("detections") else 0
            changed = signal and signal != self.last_signal.get(key,0)
            self.last_signal[key] = signal
            if not force and not changed and last is not None and at-last < (min(interval,2) if signal else interval):
                return None
            self.last_capture[key] = at
            image = image.convert("RGB").copy()
            image.thumbnail((1280,1280))
            digest = hashlib.sha256(str(image.size).encode()+image.tobytes()).hexdigest()
            existing = self.db.execute("SELECT id FROM examples WHERE profile=? AND pixel_hash=?", (profile,digest)).fetchone()
            if existing:
                return existing[0]
            size = sum(p.stat().st_size for p in (self.root/"frames").glob("*.jpg"))
            if self.db.execute("SELECT COUNT(*) FROM examples").fetchone()[0] >= MAX_SAMPLES or size >= MAX_BYTES:
                self.warning = "Learning collection is full (500 frames / 250 MB). Existing reviewed examples are kept. Export your dataset before managing its files."
                return None
            raw = jpeg(image)
            if size+len(raw) > MAX_BYTES:
                self.warning = "Learning collection reached its 250 MB limit."
                return None
            sample_id = uuid.uuid4().hex
            # No camera URL, account, access code or credentials enter metadata.
            record = {"id":sample_id, "created_at":time.time(), "profile":profile, "source":source,
                      "session":session[:80], "print_group":"", "label":"pending", "boxes":[],
                      "pixel_hash":digest, "width":image.width, "height":image.height,
                      "suggestions":result.get("detections", []), "stage":result.get("stage","unknown"),
                      "frame_time":round(at,3) if source == "video" else None}
            path = self.root/"frames"/(sample_id+".jpg")
            path.write_bytes(raw)
            path.chmod(0o600)
            self.db.execute("INSERT INTO examples VALUES (?,?,?,?,?)", (sample_id, record["created_at"], profile,digest,json.dumps(record)))
            self.db.commit()
            self.warning = None
            return sample_id

    def get(self, sample_id):
        checked_id(sample_id)
        with self.lock:
            row = self.db.execute("SELECT record FROM examples WHERE id=?", (sample_id,)).fetchone()
        if not row:
            raise ValueError("Example not found.")
        return json.loads(row[0])

    def list(self, profile, *, include_pending=True):
        with self.lock:
            rows = self.db.execute("SELECT record FROM examples WHERE profile=? ORDER BY created DESC", (profile,)).fetchall()
        records = [json.loads(row[0]) for row in rows]
        return records if include_pending else [r for r in records if r["label"] not in {"pending","ignore"}]

    def public(self, record):
        return {**record, "image_url":f'/api/learning/examples/{record["id"]}/image.jpg'}

    def annotate(self, sample_id, annotation: Annotation):
        with self.lock:
            record = self.get(sample_id)
            record.update(annotation.model_dump(), reviewed_at=time.time())
            self.db.execute("UPDATE examples SET record=? WHERE id=?", (json.dumps(record),sample_id))
            self.db.commit()
            return self.public(record)

    def healthy_crop(self, sample_id, box, label, print_group):
        annotation = Annotation(label=label,print_group=print_group)
        if label not in {"normal","normal_first_layer"}:
            raise ValueError("Only a user-confirmed healthy region can be saved as a healthy crop.")
        bounds = Box(box=box).box
        record = self.get(sample_id)
        with Image.open(self.root/"frames"/(sample_id+".jpg")) as image:
            region = [round(v*(image.width if i%2==0 else image.height)) for i,v in enumerate(bounds)]
            if region[2]-region[0] < 32 or region[3]-region[1] < 32:
                raise ValueError("Choose a healthy crop at least 32 pixels wide and high.")
            new_id = self.capture(image.crop(region), {}, profile=record["profile"],source="crop",session=record["session"],force=True)
        if not new_id:
            raise ValueError(self.warning or "Cannot save this crop.")
        return self.annotate(new_id, annotation)

    def stats(self, profile):
        all_rows = self.list(profile)
        reviewed = [r for r in all_rows if r["label"] not in {"pending","ignore"}]
        counts = Counter(r["label"] for r in all_rows)
        try:
            split = split_groups(reviewed)
            reason = "Ready: different prints will be used for training, validation and testing."
        except ValueError as error:
            split, reason = None, str(error)
        return {"total":len(all_rows), "pending":counts["pending"], "reviewed":len(reviewed),
                "normal":counts["normal"]+counts["normal_first_layer"], "failure":counts["failure"],
                "groups":len({r["print_group"] for r in reviewed}), "can_train":split is not None,
                "training_note":reason, "warning":self.warning, "limit":MAX_SAMPLES}

    def snapshot(self, profile, destination, *, require_split=True):
        with self.lock:
            rows = self.list(profile, include_pending=False)
            if not rows:
                raise ValueError("Review some examples before exporting.")
            mapping = split_groups(rows) if require_split else None
            destination.mkdir(parents=True,exist_ok=True)
            for record in rows:
                split = mapping[record["print_group"]] if mapping else "reviewed"
                images, labels = destination/"images"/split, destination/"labels"/split
                images.mkdir(parents=True,exist_ok=True); labels.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(self.root/"frames"/(record["id"]+".jpg"), images/(record["id"]+".jpg"))
                lines = []
                for item in record["boxes"]:
                    x1,y1,x2,y2 = item["box"]
                    lines.append(f'{CLASSES.index(item["name"])} {(x1+x2)/2:.6f} {(y1+y2)/2:.6f} {x2-x1:.6f} {y2-y1:.6f}')
                (labels/(record["id"]+".txt")).write_text("\n".join(lines))
            manifest = {"profile":profile,"digest":dataset_digest(rows),"groups":mapping,"examples":rows}
            (destination/"manifest.json").write_text(json.dumps(manifest,indent=2))
            if mapping:
                (destination/"dataset.yaml").write_text(f'path: {json.dumps(str(destination.resolve()))}\ntrain: images/train\nval: images/val\ntest: images/test\nnames: [spaghetti, stringing, zits]\n')
            return manifest

    def close(self):
        with self.lock:
            self.db.close()

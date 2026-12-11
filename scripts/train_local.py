#!/usr/bin/env python3
"""Train from reviewed local data, evaluate frozen held-out prints, never deploy."""
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from PIL import Image
from app.config import MODEL, MODEL_SHA256, DetectionConfig
from app.detector import Detector
from app.ensemble import overlap
from app.training import atomic_json, quality_gate


def evaluate(detector, records, dataset, settings):
    normal_count = failures = fp = hits = extra = 0
    for record in records:
        image_path = dataset/"images/test"/(record["id"]+".jpg")
        with Image.open(image_path) as image:
            image = image.convert("RGB")
            result,_ = detector.predict(image,settings)
        found = result["detections"]
        if record["label"] != "failure":
            normal_count += 1
            fp += bool(found)
            extra += len(found)
            continue
        failures += 1
        used = set()
        matched = 0
        for truth in record["boxes"]:
            expected = [v*(record["width"] if i%2==0 else record["height"]) for i,v in enumerate(truth["box"])]
            candidates = [(overlap(expected,d["box"]),i) for i,d in enumerate(found) if i not in used and d["class"]==truth["name"]]
            score,index = max(candidates,default=(0,None))
            if score >= .5:
                used.add(index); matched += 1
        hits += matched == len(record["boxes"])
        extra += len(found)-len(used)
    return {"normal_count":normal_count,"failure_count":failures,"normal_false_positives":fp,
            "failure_hits":hits,"failure_recall":round(hits/max(1,failures),4),"extra_boxes":extra}


def main():
    directory = Path(sys.argv[1]).resolve()
    job_path = directory/"job.json"
    job = json.loads(job_path.read_text())
    try:
        os.environ.setdefault("YOLO_CONFIG_DIR",str(directory/"ultralytics"))
        os.environ.setdefault("MPLCONFIGDIR",str(directory/"matplotlib"))
        import torch
        torch.set_num_threads(2)
        from ultralytics import YOLO
        from ultralytics.utils import SETTINGS
        SETTINGS.update({"sync":False})
        if hashlib.sha256(MODEL.read_bytes()).hexdigest() != MODEL_SHA256:
            raise RuntimeError("Base model checksum mismatch.")
        job["status"] = "training"; atomic_json(job_path,job)
        model = YOLO(str(MODEL),task="detect")
        def progress(trainer):
            job["epoch"] = min(trainer.epoch+1,job["epochs"])
            atomic_json(job_path,job)
        model.add_callback("on_fit_epoch_end",progress)
        model.train(data=str(directory/"dataset/dataset.yaml"),epochs=job["epochs"],imgsz=416,
                    batch=4,device=job["device"],workers=0,optimizer="AdamW",lr0=.0001,freeze=10,
                    patience=3,seed=42,deterministic=True,amp=False,plots=False,save=True,
                    mosaic=0,mixup=0,fliplr=0,flipud=0,translate=.05,scale=.15,
                    project=str(directory/"fit"),name="candidate",exist_ok=False,verbose=False)
        if (directory/"cancel").exists():
            job.update(status="cancelled",can_activate=False,error="Training cancelled.")
            return
        checkpoint = directory/"fit/candidate/weights/best.pt"
        if not checkpoint.is_file():
            raise RuntimeError("Training did not produce a best checkpoint.")
        shutil.copyfile(checkpoint,directory/"candidate.pt")
        job.update(status="evaluating",sha256=hashlib.sha256((directory/"candidate.pt").read_bytes()).hexdigest())
        atomic_json(job_path,job)
        manifest = json.loads((directory/"dataset/manifest.json").read_text())
        test = [r for r in manifest["examples"] if manifest["groups"][r["print_group"]]=="test"]
        settings = DetectionConfig.model_validate(job["settings"])
        base = Detector(); base.warm(settings)
        if base.status != "ready":
            raise RuntimeError(base.error)
        reference = job.get("reference",{})
        if reference.get("version","base") != "base":
            base.select_checkpoint(Path(reference["path"]),reference["sha256"],reference["version"],settings)
        baseline = evaluate(base,test,directory/"dataset",settings)
        base.select_checkpoint(directory/"candidate.pt",job["sha256"],job["id"],settings)
        candidate = evaluate(base,test,directory/"dataset",settings)
        gate = quality_gate(baseline,candidate)
        job.update(status="completed",baseline=baseline,candidate=candidate,gate=gate,can_activate=gate["passed"],
                   evaluation_note="Small local test split grouped by print. Repeated tuning can overfit it; more independent prints are needed for stronger evidence.")
    except BaseException as error:
        job.update(status="failed",can_activate=False,error=str(error)[:800])
    finally:
        atomic_json(job_path,job)


if __name__ == "__main__":
    main()

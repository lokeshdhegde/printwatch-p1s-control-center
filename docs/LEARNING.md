# Learning from your own camera

Printwatch collects unannotated original frames during live monitoring and Video lab analysis. Collection is local and enabled by default for this requested workflow. Learning is supervised: camera access alone does not tell the model which frames are healthy or failed. Model guesses remain suggestions and are never automatically accepted as labels.

## Use it

1. Open **Learning**. Choose a camera profile, such as `p1s-main`. Use a new profile for another camera/view; physically moving a camera also needs a new profile.
2. Leave **Collect frames** enabled, then run Live monitor or a Video lab test. Ordinary frames are sampled at the configured interval (default 10 seconds). New uncertain/failure signals are collected immediately; continuing findings can be collected every 2 seconds. Duplicate pixel images are skipped. You can also **Save current live frame** or **Import photo**.
3. Select a frame. Choose **Normal print**, **Healthy first layer**, or **Failure**. For failure, draw boxes around every actual defect, choosing its class. Predictions are shown as text suggestions; you must supply and save the labels yourself.
4. Give each physical print a **Print / recording ID**. All frames and clips from the same print must share that ID. Do not give adjacent frames different IDs to satisfy the split requirement.
5. If a failed frame also contains a healthy bed pattern, choose a healthy label, enable **Save one drawn healthy region**, and draw just that region. This creates a separate healthy crop; it does not relabel the failed whole frame as healthy.
6. Once enough diverse reviewed examples exist, stop monitoring/video tests and choose **Train & evaluate candidate**. Training uses the existing local YOLO checkpoint and your reviewed examples. It does not train Obico's specialist or send camera frames to a service.
7. Inspect the candidate's healthy false alarms, failure localization, and acceptance reasons. A passing candidate offers **Use checked model**. Model changes require idle monitoring/video/training, leave auto-pause disarmed, and can be rolled back using **Restore original detector**.

Collection does not automatically retrain or replace an active model. These steps prevent unreviewed errors, such as labelling the intended spirals as spaghetti, from being reinforced.

## Data and evaluation

The first training gate requires at least **36 reviewed frames**, including at least **10 healthy and 10 boxed failures**. There must be separate physical prints for training, validation and testing. The two holdout prints each need at least four healthy and four failure frames, and the remaining training prints need both categories. These are minimum functional checks, not evidence that 36 frames guarantee an accurate model.

Training/validation/test assignment is made by whole print ID. Exact duplicate pixels within a camera profile are deduplicated. This does not detect two similar clips mistakenly given different print IDs; the person reviewing must keep the grouping accurate. Dataset snapshots are immutable copies of reviewed labels and images, so edits during training do not alter the job's evaluation data.

The candidate fine-tunes the original YOLO weights, with a frozen early backbone, a low learning rate, a default of 10 epochs, and CPU or Apple MPS. Training runs in a separate local process while camera monitoring and video tests are stopped. An OS lease prevents overlapping video/training workloads between app instances.

Evaluation runs the actual image detector, including configured crops and the Obico ensemble where enabled, on the held-out test print. A failure frame counts as located only if all human defect boxes have matching classes and boxes with IoU at least 0.5. Healthy frames must have no returned detections. Extra boxes are counted separately.

To pass the local gate, the candidate must:

- Have at least four healthy and four failure test frames.
- Produce zero healthy-frame false alarms in that test split.
- Locate at least 70% of the failure test frames, with no loss relative to the detector currently in use.
- Add no extra incorrect boxes relative to that detector.
- Show at least one measured improvement in recall, healthy false alarms, or extra boxes.

The UI never switches models automatically. Activation rechecks the reviewed-label digest, camera configuration fingerprint, detector settings, and checkpoint checksum. Label edits or view/settings changes since evaluation require a new build/check. Camera/source/crop or detector-setting changes while a custom model is selected restore the original detector. A failed checkpoint load restores the previous in-memory detector. A corrupt saved selection falls back to the original model on startup.

These gates do not establish deployment accuracy. Small holdouts, incorrect human labels, unrepresentative cases, and repeated tuning against the same test print can still lead to overfitting. More genuinely independent healthy and failed prints are needed. The existing early-layer alert-only guard, model-agreement requirement, arming, freshness, and pause-policy rules remain in place for custom models.

## Storage and portability

- Original frames and labels live under `data/learning/`, not in the Git source tree.
- Collection stops at **500 frames or 250 MB**. Reviewed examples are not silently deleted. Turning off collection stops automatic saving; explicit import/save actions remain available.
- Camera URLs, access codes, and Cloud tokens are not included in dataset metadata. Images themselves can show your print/workspace and remain local.
- **Export reviewed dataset** creates a ZIP containing canonical JPEGs, normalized YOLO label files (empty for healthy frames), print IDs, and a manifest. Pending/ignored frames are excluded. Train jobs additionally contain a grouped dataset configuration, training log, candidate checkpoint, checksum, and evaluation report.
- The active version is recorded locally. The original downloaded weights remain intact. On a Pi, prefer inference; train on the Mac. Custom PyTorch checkpoints are not automatically exported to NCNN.

## Verification and sources

Automated tests cover raw-frame capture, no implicit labels, sampling transitions, duplicates, healthy crops, grouping, export isolation, storage limits, mutation restrictions, rejected/stale/tampered candidates, activation/rollback, and shared compute locking.

`scripts/smoke_learning.py` runs a real one-epoch local training job on 36 synthetic diagnostic images. It checks that a candidate checkpoint is produced, the invalid diagnostic model is rejected by the failure-localization gate, and the original detector remains active. It sends zero printer commands and makes no print-detection accuracy claim.

Implementation references: [Ultralytics local training](https://docs.ultralytics.com/modes/train/), [YOLO annotation/dataset format](https://docs.ultralytics.com/datasets/detect/), and [model testing and leakage guidance](https://docs.ultralytics.com/guides/model-testing/).

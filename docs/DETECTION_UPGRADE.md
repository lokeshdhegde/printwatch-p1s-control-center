# Detection upgrade — 5 November 2026

Printwatch now combines the requested YOLO checkpoint with Obico's public spaghetti detector. The same image detector, thresholds, crop handling, and temporal review run in Video lab and Live monitor. This is an inference/policy upgrade; the YOLO weights have not been retrained.

## Correction after the user supplied counterexamples

The two cropped screenshots initially returned **zero detections** at the default thresholds. The earlier test-set result did not validate these frames. A closer-crop experiment found the hanging tangle with YOLO, while Obico still did not corroborate it. The old 320-pixel detail-view cutoff skipped these 606×194 and 682×296 images entirely.

`ensemble-2` now adds overlapping square views for wide/tall inputs down to a 128-pixel short edge. On these exact screenshots it marks the suspended tangle at 69.32% / 70.92%, with no spaghetti box on the flat spiral region. These remain **single-model, unconfirmed candidates**, not independently verified failures. This is a targeted regression result, not evidence of generalization. Source images, before/after outputs and the crop experiment are retained privately under `data/research/user-cases/`.

The previous early-layer guard only excluded stringing/zits, so a pair of false spaghetti predictions could still qualify for pause. It now blocks **all** automatic pause on layers 1–3 and unknown layers by default, independently in model evidence, the pause policy, the arming endpoint, and just before dispatch. Alerts and manual controls remain available. Fresh layer status above 3 is required to arm with this guard enabled. This deliberately means a real early-layer failure needs manual pause; it is not a claim that the model can distinguish every flat spiral from loose filament. Later-layer false pauses remain possible.

## What changed

- **Two local models:** YOLO retains spaghetti/stringing/zits labels. Obico adds a detector specialized in loose-filament spaghetti. Each retains its own score; different score scales are not averaged or presented as a combined probability.
- **Full view, four overlapping detail crops, and square views for wide/tall images:** both models inspect the full configured region and four 65%-size views (when large enough), plus overlapping squares that preserve the shape of small tangles in wide/tall views. This enlarges small defects. All boxes are restored to original image coordinates and duplicates within a model are suppressed. Several crops of the same model never count as independent agreement.
- **Separate findings from failure alerts:** a lone YOLO spaghetti finding remains unconfirmed in Ensemble mode. Stringing and zits are advisory. The specialist's findings can start a possible-failure review. Independent, overlapping findings retain each model's original labels and scores.
- **Causal temporal review:** red requires evidence in the same region in at least three of the last five analyzed frames, spanning at least two sampling intervals (capped at two seconds). Empty frames and stale gaps clear a current red result. A short clip can show checking without lasting long enough to confirm. An image has no temporal confirmation.
- **Auto-pause remains stricter:** by default, both models must locate spaghetti in the same region, the YOLO score must meet the pause threshold, and the existing same-class consecutive-frame/duration/warm-up/freshness/job-state/arming rules must all pass. A specialist-only red alert does not automatically authorize a pause. Spatially unrelated findings cannot build one pause streak.
- **Early-layer guard:** no class can trigger automatic pause on layers 1–3 or with unknown layer context while the guard is enabled, even if both models agree. A real early-layer failure must be paused manually. Live stage comes from fresh printer layer reports; image/video tests have an explicit stage selector. The guard does not claim to validate first-layer adhesion.
- **Video sampling:** short uploaded clips default to five analyzed frames/sec; stream tests default to two. These are requested sampling rates, not promises of achieved real-time throughput. Existing video results keep their old findings; re-run them to compare.

For later Raspberry Pi use, select **Fast YOLO**, disable detail crops, and use a smaller input. That mode does not load the 202 MB Obico network during startup. Pi performance has not been measured.

## Model and dataset research

The requested [Hugging Face model](https://huggingface.co/ApatheticWithoutTheA/3D-Print-Failure-Detector) is still the pinned YOLO checkpoint documented in RESEARCH.md. It provides defect boxes; normal geometry and small, low-contrast strands remain difficult cases.

The selected specialist is the [Obico server's public ONNX model](https://github.com/TheSpaghettiDetective/obico-server/blob/release/ml_api/model/model-weights.onnx.url). Its maintainer's [ONNX adapter](https://github.com/TheSpaghettiDetective/obico-server/blob/release/ml_api/lib/onnx.py) establishes RGB, 0–1 float input, 416×416 resize, normalized boxes, and separate confidence output. Printwatch implements the required inference independently with CPU ONNX Runtime; it does not install the Obico server or send frames to Obico.

```
URL: https://www.obico.io/static_pub/ml-models/model-weights-5a6b1be1fa.onnx
Local: models/spaghetti-obico.onnx
Bytes: 202223918
SHA-256: 0a6ebd8e30dbf6a450c50f9c0a5406f04ba7eb1c99fd5996e888c78bb383b9aa
```

Two lighter alternatives were downloaded and tested, but **not selected for runtime fusion**:

- [PrintGuard](https://github.com/oliverbravery/PrintGuard), ShuffleNetV2 encoder plus success/failure prototypes. Pinned research revision `fab9786e52e3eabb9e0f13bc4e51559ad19ce60e`. ONNX SHA-256 `853f8653483ba062c6c2f5779869a2898f4f8fe6d4e0974f5f131354462b3f22`. Correct preprocessing and unnormalized Euclidean embeddings were checked. On the saved clip it preferred the success prototype despite visible loose filament. Requiring its agreement would hide this failure.
- [MobileViT-XXS](https://huggingface.co/Masamsa/3d-print-failure-mobilevit-xxs), revision `5d37bb86abb584f1ff69ecb8f86ca609a3ce85ef`, ONNX SHA-256 `6416a94903810842313614260ba6d6800edb284e4c080970cc395b917891debb`. Its config/training metadata say normal=0, failure=1, contradicting the model card's label table. The config mapping, BGR channel order, 256-pixel crop, and 1/255 scaling were used. It missed much of the clip and the obvious failed-print photo in this test, so it was not made a veto or automatic trigger.

Downloaded the 44.9 MB [bshaurya healthy/failure dataset](https://www.kaggle.com/datasets/bshaurya/3d-printing-success-failure-dataset-finetuned), version 1. Kaggle lists MIT licensing. There are 226 train / 63 validation / 35 test images; the archive SHA-256 is `353624f16224a82aa1ec0236c5233c723357fba970b475d6ceb0045ddfc4fcda`. Files are local under `data/datasets/success-failure-v1`. This is useful for regression comparisons, not sufficient camera-specific training data. No checkpoint was trained on these downloads during this change.

Other sources reviewed: [Edge-FDM dataset curation](https://github.com/oliverbravery/Edge-FDM-Fault-Detection), the [Cambridge nozzle-camera dataset](https://www.repository.cam.ac.uk/items/6d77cd6d-8569-4bf4-9d5f-311ad2a49ac8), [Virginia Tech first-layer project](https://cv.viola.dev/), [Javiai's small object-detection dataset](https://huggingface.co/datasets/Javiai/failures-3D-print), and the [Trier defect/normal dataset](https://zenodo.org/records/18628777). Nozzle closeups have a different viewpoint from the P1S chamber camera. The Javiai listing has unknown licensing. The Trier download is 48.4 GB. Those were not bulk-downloaded or blindly mixed into training.

## Measured diagnostic comparison

Settings were fixed before this comparison: YOLO threshold 0.55, specialist threshold 0.40; baseline is the original single-view YOLO; upgrade is both networks with overlapping crops. Results are in `docs/detection-benchmark.json`, with per-image/per-frame records locally in `data/research/detection-benchmark.json`.

| Published test split (35 images) | Original | Upgrade |
| --- | ---: | ---: |
| Failure-labelled images flagged | 9 / 20 | 19 / 20 |
| Healthy-labelled images flagged | 0 / 15 | 1 / 15 |
| Failure-labelled images missed | 11 | 1 |

This comparison is **not an independent accuracy estimate**: overlap between internet photos and the public models' training data is unknown, labels are binary rather than defect-specific, and it contains no dedicated first-layer ground truth. The remaining failure-labelled miss has visible stringing, which the application treats as advisory. The healthy-labelled false positive contains stray filament outside the build plate; crop the inspected region to the bed to reduce this source of false alarms.

The original `m2-res_720p.mp4` upload was already deleted by the app's existing retention policy. A saved 6.8-second, 34-frame annotated review was available. On that recompressed input, single-view YOLO found zero frames at 0.55; the earlier original-upload result had one flagged frame. The upgrade found possible failures in four frames and reached a sustained possible-failure result at **6.6 seconds** at 5 fps. The early flat-loop frame at 3.6 seconds was clear in this re-run. This is a diagnostic reproduction, with prior annotation/compression and no human-labelled onset; it is not a video recall benchmark. Lower sampling rates can miss this brief ending.

Measured median upgraded inference was approximately **474 ms/frame** with the additional square views (the earlier build measured about 276 ms/frame) on this development Mac, excluding capture and network/control delay. Cold startup is slower. This number does not establish Pi performance or a guaranteed camera-to-pause delay.

## Reproduce

```bash
./setup.sh
.venv/bin/python scripts/download_dataset.py
.venv/bin/python scripts/benchmark_detection.py \
  --dataset data/datasets/success-failure-v1 --split test \
  --clip /absolute/path/to/original-print.mp4 --fps 5
.venv/bin/python -m pytest -q
.venv/bin/python scripts/smoke_test.py
```

For the exact saved diagnostic input, use `data/research/input-m2-review.mp4` and add `--clip-is-annotated`. Public data alone cannot establish that the user's healthy first layers will stay clear. Representative original P1S healthy first-layer frames and real failures, grouped by print job with separate validation jobs, are needed before camera-specific fine-tuning or stronger performance claims.

The current guard tests include persistent, high-confidence, two-model false spaghetti findings on early/unknown layers, a detector that incorrectly marks them pause-eligible, and API arming before/after layer 3. These verify command prevention, not visual classification accuracy. Primary guidance: [Obico false-alarm documentation](https://www.obico.io/docs/user-guides/failure-detection-false-alarms/) explicitly acknowledges pattern confusion; [Ultralytics model-testing guidance](https://docs.ultralytics.com/guides/model-testing) recommends representative data and separation of evaluation data.

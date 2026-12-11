# Research and implementation notes

Sources checked during the build; checkpoint pinned rather than following a mutable `main` download.

See [the 5 November ensemble upgrade](DETECTION_UPGRADE.md) for model comparisons, downloaded dataset, current inference rules, and measured limits. The original model and protocol research below remain relevant.

## Requested model

[ApatheticWithoutTheA/3D-Print-Failure-Detector](https://huggingface.co/ApatheticWithoutTheA/3D-Print-Failure-Detector) provides an Ultralytics object detector for spaghetti, stringing, and zits. The model card reports training on a custom 9,000+ image collection and held-out mAP@50–95 values of 0.82 / 0.60 / 0.45 respectively, with 0.623 overall. Those are the uploader’s reported metrics, not an independent validation on this user’s P1S prints. Confidence scores are model scores, not calibrated probabilities that a print has failed.

The card calls the base architecture YOLOv11s, but the downloaded checkpoint’s loaded Ultralytics architecture metadata reports **scale `n`**. The actual file is approximately 5.5 MB. The application uses that actual supplied checkpoint; it does not silently substitute a different YOLO model. Treat the card/checkpoint discrepancy as a limit on attributing the card’s performance claims to this exact artifact.

Pinned artifact:

```
repository: ApatheticWithoutTheA/3D-Print-Failure-Detector
revision: ab1f9479f5561ae7b50bb50518bafc2da06b622b
remote filename: yolov11-3d-print-failure-detection
local filename: models/failure-detector.pt
size: 5471635 bytes
SHA-256: 62280c0d45c743c288f4e5906bd8dec51ca13057253c6f4f14192709bf094815
```

The remote filename has no extension; the local `.pt` extension lets Ultralytics identify the format correctly. The downloader verifies SHA-256 before installing it. The application verifies the original checkpoint again before loading. Arbitrary uploaded model files are not accepted. PyTorch checkpoints are executable serialization formats, so the download is limited to this user-requested, pinned source.

[Ultralytics prediction documentation](https://docs.ultralytics.com/modes/predict/) supports direct image inference and exposes boxes, classes, and scores. Printwatch performs capture separately and passes individual current frames to the model. This avoids retaining an unbounded video inference queue. On the development Mac, three neutral-frame inference calls took 1364 ms / 19 ms / 20 ms in one process at 640 input size; initial import/loading had additional cold-start overhead. This is an installation measurement, not a camera-to-printer response benchmark or accuracy validation.

## Why repeated evidence and explicit arming

The detector has no temporal understanding or job context. A single frame can confuse normal geometry, reflections, or background filament with a defect. The application therefore adds a same-class consecutive-frame rule, duration, confidence cutoff, warm-up, job-state gating, stale-input checks, and one-attempt latching. These are application design choices, not capabilities provided by the checkpoint.

Spaghetti is the initial automatic trigger. Stringing and zits remain visible but do not pause by default, reflecting their more subtle appearance and weaker reported model metrics. Uploaded photo tests never enter the live policy path.

## P1S / P1P integration

[Bambu’s official third-party integration update](https://blog.bambulab.com/updates-and-third-party-integration-with-bambu-connect/) describes optional LAN Developer Mode and notes that the raw protocols are not officially supported. P1 firmware 01.08.02.00 and later introduced signature authorization. The connected P1S reports 01.10.00.00 and `flag3 = 90783`, whose authorization bit is set. [Home Assistant’s current integration overview](https://github.com/greghesp/ha-bambulab/blob/main/docs/index.mdx) documents loss of write controls while remaining Cloud-connected; [its status parser](https://github.com/greghesp/ha-bambulab/blob/main/custom_components/bambu_lab/pybambu/models.py) and [flag definitions](https://github.com/greghesp/ha-bambulab/blob/main/custom_components/bambu_lab/pybambu/const.py) define `fun & 0x20000000` and the newer `flag3 & 0x10000` fallback. A nonempty valid `fun` is authoritative. Printwatch detects these flags and blocks direct print controls/auto-pause when signatures are required. Ordinary Cloud MQTT login does not sign commands. An authorized SDK/partner integration is not part of this implementation. A valid MQTT login does not establish that every control command is authorized.

Protocol behavior was checked against the original maintainer’s [ha-bambulab client implementation](https://github.com/greghesp/ha-bambulab/blob/main/custom_components/bambu_lab/pybambu/bambu_client.py) and [command definitions](https://github.com/greghesp/ha-bambulab/blob/main/custom_components/bambu_lab/pybambu/commands.py). The Printwatch code implements the small required protocol surface independently:

- TLS MQTT broker at port 8883, username `bblp`, LAN access code password.
- Subscribe to `device/{serial}/report`, publish to `device/{serial}/request`, and request `pushall` on connect.
- Merge incremental print reports. Recognized status deltas can refresh a recently explicit state; a baseline older than two minutes blocks controls. Request full status every 20 seconds and version information on connection. Only a new explicit state increments command-confirmation revision.
- `print.command` values `pause`, `resume`, `stop`; chamber LED control through `system.ledctrl`.
- Native P1 camera connection on TLS port 6000, an 80-byte little-endian login packet, then 16-byte frame headers followed by length-bounded JPEG payloads. TCP/TLS reads are reassembled exactly rather than assuming packet boundaries equal image boundaries.

Printer control waits for a subsequent matching state. A broker publish acknowledgement is only delivery. A timeout is surfaced as an unconfirmed command with an activity record, not success. Chamber-light delivery is reported separately because this implementation does not confirm the LED state.

No printer-file upload, print initiation, arbitrary G-code, motion commands, heater control, or firmware changes are part of this app. The scope is monitoring and managing an existing print.

## Optional Bambu Cloud account connection

Added password, email verification, passwordless email-code, and authenticator-code sign-in, with region selection. Protocols were checked against the maintainer’s [Bambu Cloud implementation](https://github.com/greghesp/ha-bambulab/blob/main/custom_components/bambu_lab/pybambu/bambu_cloud.py), [regional endpoint mapping](https://github.com/greghesp/ha-bambulab/blob/main/custom_components/bambu_lab/pybambu/utils.py), and the original [OpenBambuAPI HTTP](https://github.com/Doridian/OpenBambuAPI/blob/main/cloud-http.md) and [MQTT](https://github.com/Doridian/OpenBambuAPI/blob/main/mqtt.md) research.

The app uses `/v1/user-service/user/login`, `/v1/user-service/user/sendemail/code`, and, for authenticator verification, the website’s `/api/csrf` and `/api/sign-in/tfa` with the same scoped cookie session. Bound printers are obtained through `/v1/iot-service/api/user/bind`. Opaque tokens use the preference API to obtain the MQTT account ID; JWT metadata may supply it, but the token must first succeed against the authenticated printer-list API.

Global Cloud MQTT uses `us.mqtt.bambulab.com:8883`; Mainland China uses `cn.mqtt.bambulab.com:8883`, both with verified TLS. The username is `u_<account ID>` and the password is the access token. Local printer control remains a separate selectable transport. Token expiry marks cloud telemetry stale and prevents automatic control. Broker delivery still needs subsequent printer-state confirmation before a pause/resume/stop is reported as successful.

Passwords, codes, access tokens and TFA challenge keys are never returned by the public status API or included in provider error messages. Cloud accounts/passwords/tokens are now remembered in an encrypted local vault, with a macOS Keychain encryption key. Challenges and verification codes remain memory-only. User account authentication and real printer status have been exercised; mocked protocol tests cover the flows and rejection cases. Bambu’s firmware authorization requirements still apply. This integration does not implement cloud video or bypass provider security checks.

## Raspberry Pi route

[Ultralytics Raspberry Pi deployment guidance](https://docs.ultralytics.com/guides/raspberry-pi/) recommends ARM-optimized formats such as NCNN and smaller inputs for constrained CPUs. Its published benchmarks are for other model/format combinations; they do not predict this checkpoint’s exact speed. The project retains the same backend/UI and adds an optional NCNN export path. Pi hardware testing has not been performed.

The Linux dependency source follows [uv’s official PyTorch integration guide](https://docs.astral.sh/uv/guides/integration/pytorch/) so Linux selects CPU builds. Browser access can stay on the Mac using an SSH tunnel to the Pi; a native P1S camera or network/USB camera attached to the Pi keeps capture independent of the dashboard.

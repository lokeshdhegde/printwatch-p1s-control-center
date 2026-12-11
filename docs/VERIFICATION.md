# LAN control/file workspace — 6 November 2026

- **51 focused tests passed** across the new LAN workspace and existing authorization, telemetry and hardware-boundary suites. Coverage includes bounded commands, active-job/cold-extrusion interlocks, AMS targeting, camera commands, reported versus estimated grams, real-status animation directions, sliced-plate parsing, hostile archive rejection, local-only import, separate FTPS transfer, reviewed print start, explicit confirmation, and persisted print defaults.
- Added the P1S control panel, print-file library/plate options/AMS mapping, separate Send and Start actions, SD cache import, profile JSON import/export, and live filament grams/motion while preserving existing details. JavaScript syntax and Python compilation checks passed.
- Hardware-affecting actions use typed requests and fresh LAN authorization checks; protected connections stay blocked. No print, heater, axis, extrusion, load/unload or camera-setting commands were sent to the physical printer. Actual SD transfer and physical print/control behavior remain for user validation; no claim of hardware validation is made.

---

# Black dashboard and full P1S telemetry — 6 November 2026

- **154 automated tests passed**, including actual P1 field-shape normalization, raw/level humidity units, real zero versus unknown values, empty slots, external/multiple AMS selection, nested slot delta preservation, full-array replacement, credential/URL redaction, malformed sensor input, module parsing and public telemetry serialization. JavaScript syntax checks passed for the application, Cloud and telemetry code.
- Added the graphite/black theme throughout the frontend, an expanded Printer page, live AMS spool cards in Overview and Printer, slot details, fan bars, hardware/connection/job/firmware/health/camera panels, and a searchable/exportable full-status viewer.
- Read-only telemetry was received from the actual P1S over LAN: one AMS, four populated slots, humidity/raw level, AMS temperature, filament presets/colors/remaining values, four fan values, hardware and five firmware modules. The user's current print progressed to FINISH during the work; no print-control commands were sent.
- Selected the saved IP/LAN MQTT connection for the requested local telemetry. The app reports fresh local status and retained the saved Cloud login. Physical printer network/Developer Mode was not changed. The command-signature restriction remains visible and enforced.
- Browser checks on the real dashboard verified live values, expandable spool metadata, a humidity search returning the two actual matching fields, navigation between Overview and Printer, four-column desktop material layout and compact responsive navigation. No browser console errors were reported. Temporary viewport overrides were reset.
- The prior stopped camera-monitor state was preserved after loading the update. Screen captures show the current/last-frame state as labeled; the UI does not claim stopped capture is live. Unknown measurements are shown as unknown, and the P1S's raw chamber placeholder is not treated as a real sensor.

---

# Printer command authorization correction — 6 November 2026

- **144 automated tests passed**, including the real 01.10.00.00 P1S authorization-flag regression, fun/flag3 precedence, protected Cloud firmware fallback, blocking manual/API/automatic commands, rejecting a pending dispatch when authorization changes, matching rejection responses to command/sequence, and keeping firmware metadata separate from fresh job-state evidence.
- Read-only diagnostics on the connected P1S found **OTA firmware 01.10.00.00** and **flag3 90783**, including the authorization-control bit. The existing unsuccessful user commands had been sent using Cloud MQTT, so changing only LAN/Cloud transport would not solve them.
- Current [Home Assistant documentation](https://github.com/greghesp/ha-bambulab/blob/main/docs/index.mdx) describes the same protected-firmware write restriction. Signature flag meanings were checked against its [PrintFun parser](https://github.com/greghesp/ha-bambulab/blob/main/custom_components/bambu_lab/pybambu/models.py) and [constants](https://github.com/greghesp/ha-bambulab/blob/main/custom_components/bambu_lab/pybambu/const.py).
- The app now requests firmware on connect, publishes the command-compatibility state, shows MONITORING ONLY and an actionable explanation, blocks unsigned print commands/auto-pause arming when signing is required, handles explicit command rejection, and retains state-confirmed command success semantics. Camera/status/light paths are independent; light delivery remains unconfirmed unless visually inspected.
- The update is running at the existing port 8765. Persistent login/settings are retained, and the prior stopped/running camera state is preserved after reload. No pause/resume/cancel, mode changes or firmware changes were sent. An authorized signed-command integration is **not implemented**; current protected Cloud mode remains monitoring-only.

---

# Connection and credential update — 6 November 2026

- **123 automated tests passed**. Added coverage for encrypted vault reopening, Keychain fallback consistency, remembered Cloud sessions/passwords, deliberate sign-out/forget, masked secrets, partial settings saves, preserving manual printer credentials, matching-serial discovery, macOS capture permissions, delta status freshness, status-only refresh requests, startup connection, and disarmed camera startup.
- Real pinned-model HTTP smoke passed: image inference, fresh live-frame analysis, six sampled video frames and a decodable annotated MP4; no printer commands sent.
- The connected P1S returned a **1280×720 native camera frame while staying in Cloud mode**. Its matching SSDP advertisement supplied the missing IP, which was saved. Existing Cloud MQTT status was observed, including partial updates that outlived the old state-only freshness timer.
- The MacBook Air camera returned a real **1920×1080 frame** with authorized AVFoundation capture. Browser UI QA using the server-side native source reached ten analyzed frames and stayed live across Image lab / Live monitor navigation. Camera source selection survived an app page reload.
- A real macOS Keychain synthetic test reopened the encrypted vault successfully, confirmed no plaintext test secret in the encrypted file, and checked 0600 permissions. The temporary synthetic Keychain item was removed.
- Browser-based getUserMedia permission testing was blocked by automatic approval review; it was left optional. Native Mac webcam capture was verified. The temporary QA server and camera data were removed.
- Updated app is running at **127.0.0.1:8765**, with printer IP, serial, access code, source and account identifier preserved. The previous server stored its Cloud token only in memory; one new sign-in in the updated app is required to populate persistent credentials. The user chose to perform the final account/connection check themselves.
- Saved printer auto-connect and camera auto-start are enabled; reconnect/status maintenance runs server-side and page navigation does not disconnect it. Full status requests run every 20 seconds; recognized delta pushes refresh a recently confirmed state without counting as command acknowledgments. An explicit state baseline still expires after two minutes.
- No pause, resume, cancel, temperature, axis or light commands were sent. Real pause/resume/cancel behavior and Raspberry Pi performance remain unverified. Auto-pause always starts disarmed.

Earlier records below describe their versions at the time; the persistence/startup behavior above supersedes those notes.

---

# Learning workflow verification — 5 November 2026

- **109 automated tests passed** with the original detection/printer/Cloud/video tests and the new learning suite.
- A real one-epoch YOLO fine-tuning smoke test produced a candidate from 36 synthetic diagnostic images. Its held-out failure-localization check correctly rejected it. The original detector remained selected; no printer commands were sent. This is a training-pipeline check, not print-detection accuracy evidence.
- The real HTTP image/live/video smoke test still passes with automatic learning capture enabled.
- Learning covers original-frame capture, human boxes/healthy labels, healthy crops from mixed frames, print-group train/validation/test separation, immutable dataset export, storage limits, shared training/video lock, reference-model comparison, no automatic deployment, checksum verification, stale-label/settings rejection, and rollback.
- Browser QA verified the Learning page, four pre-reviewed examples from the user’s two screenshots/healthy crops grouped as one print, the insufficient-data training block, drawing a temporary second box, undoing it, and saving the original correction.
- Collection can be disabled. No camera URLs, passwords, access codes or Cloud tokens are stored in training metadata. Original camera images stay local under `data/learning`.

See [Learning](LEARNING.md) for the workflow, acceptance criteria and limits. No model trained on the user's prints is claimed to be ready; representative reviewed data from separate prints is still required.

---

# Current verification — 5 November 2026

- **90 automated tests passed**, including independent model agreement, separate score scales, spatial association, duplicate-view handling, early/unknown-layer cosmetic pause prevention, first-layer spaghetti alert-only behavior, 3-of-5 temporal review at 5 fps, stale gaps, ONNX RGB/box mapping, and the existing API/Cloud/MQTT/video/policy boundaries.
- Real model HTTP smoke test passed for image, live browser-frame inference, six-frame video analysis, and decodable annotated MP4. **Zero printer commands sent.**
- A 35-image public test split and the saved user's diagnostic clip were compared with both real models. Results/limitations: `DETECTION_UPGRADE.md` and `detection-benchmark.json`. This is not an independent accuracy validation or first-layer adhesion classifier.
- JavaScript syntax, Python compilation, and shell syntax checks passed.
- Browser verification completed on the updated Video lab: 34 analyzed frames, 9 frames with possible/advisory findings, 1 sustained-alert frame; H.264 duration 6.8 s and a successful seek to 6.6 s. The source was the previously saved review, not an uncompressed original. The Settings UI shows Ensemble, overlapping crops, separate thresholds, two-model pause agreement, and early-layer protection.
- `ensemble-2` adds a regression check on the user’s two screenshots: the suspended tangle is localized at 69% / 71%, without a spaghetti box on the flat spiral region. Both findings remain unconfirmed. Early/unknown layers cannot auto-pause even if both models are confidently wrong. This is a targeted check, not general first-layer validation.
- Restarted the idle app to load `ensemble-2`, then checked both supplied screenshots through the actual HTTP image API. Both locate the hanging tangle (69% / 71%), neither puts a spaghetti-box center in the user-identified normal spiral region, and every result is marked pause-ineligible. No printer commands were sent.
- Current local build uses **127.0.0.1:8765**. Monitoring starts stopped and auto-pause disarmed. Cloud login requires signing in again after an app restart.

Not physically verified: printer/camera behavior on the user's firmware, real Bambu Cloud credentials/control, or Raspberry Pi performance. Local live inference is exercised through the browser-frame API; tests do not claim hardware command validation. The Starlette test client emits one benign adapter deprecation warning.

---

# Earlier verification record

Verified on the development Mac on 4 November 2026.

- **64 automated tests passed**, covering temporal confirmation, warm-up, class/confidence filtering, one-attempt latching, stale camera/printer input, MQTT state confirmation, pending-command withdrawal, isolated image tests, validation, and local API restrictions. Cloud tests cover password/email/TOTP flows, CSRF cookies, region mapping, credential masking, logout, device ownership, verified MQTT TLS, expiry, redirects, and nonblocking status during network requests. Video tests cover actual MP4 decoding/encoding, sampling timestamps, cancellation, stream capture simulation, URL credential exclusion, upload validation, output range requests, model isolation, and cross-instance file locking.
- **Real checkpoint smoke test passed** through the HTTP API: model loading, image analysis, snapshot retrieval, browser-frame upload, live inference, prevention of duplicate-frame analysis, rejection of arming without a printer, and clean monitor shutdown. A three-second neutral MP4 produced six analyzed frames at 2 fps and a valid annotated MP4 that decoded back to six frames. No printer command was sent.
- JavaScript syntax, Python compilation, and shell script syntax checks passed.
- Verified pinned model SHA-256: `62280c0d45c743c288f4e5906bd8dec51ca13057253c6f4f14192709bf094815`.
- Browser QA verified the live dashboard, successful upload/analysis of the neutral installation card, original/annotated result controls, and external MJPEG/RTSP settings. A narrow dashboard view and the normal desktop layout were visually inspected.
- The original temporary browser QA server used separate data and was stopped. The initial app runs on port 8765. The updated Cloud sign-in build is served on **127.0.0.1:8766**, leaving that original instance running; use the updated port for Cloud sign-in. Monitoring starts stopped and auto-pause disarmed.
- Browser verification of the Cloud update confirmed the signed-out account form, region selection, separate verification form structure, and LAN/Cloud transport selection. No real account credentials were entered or submitted during verification.
- The Video lab update is available on **127.0.0.1:8767**, preserving the existing Cloud instance on 8766. Browser verification confirmed completed results, native H.264 playback (640×360, 3 seconds, no media error), and a timeline seek to 1.5 seconds. The diagnostic clip is not a real print and makes no accuracy claim.

Not physically verified: live Bambu account sign-in, P1S LAN/Cloud MQTT login/commands, native camera behavior on the user’s firmware, external USB/network camera compatibility, and Raspberry Pi performance. These require the user’s actual account/hardware and connection details. Cloud HTTP and printer tests simulate protocol behavior; they do not claim a live account or hardware test.

The current Starlette test client emits a deprecation warning about its httpx adapter. It does not affect the passing test results or the served application.

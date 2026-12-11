# Printwatch Local

A local print failure monitor for Bambu Lab **P1S / P1P**, built around the requested [Hugging Face checkpoint](https://huggingface.co/ApatheticWithoutTheA/3D-Print-Failure-Detector). Test a photo immediately, watch a camera feed, and optionally pause a print after sustained failure detections. No subscription or cloud inference service is required.

## Start on this Mac

**Current build:** [open Video lab](http://127.0.0.1:8765/#videos) on port 8765. It includes Bambu Cloud sign-in and the improved ensemble detector. Older preview ports are no longer the current build. For an additional instance, set `PRINTWATCH_PORT` to a free local port.

```bash
cd p1s-control-center
./setup.sh
./run.sh
```

Open **[Printwatch](http://127.0.0.1:8765)**. You can also double-click `Printwatch.command` in Finder. Keep the terminal/server running. `run.sh` uses macOS `caffeinate -i` to prevent idle system sleep while it runs; closing the laptop lid, explicit sleep, or quitting the server still stops monitoring.

For a fresh installation, run `./setup.sh` first. It uses `uv` and project-local Python 3.12 when available, or an installed Python 3.12 with pip. Download/install traffic is needed for setup; normal detection uses the downloaded model locally. The Python environment, cache, model, and print images are excluded from Git.

## Improved video and first-layer handling

The default **Ensemble** mode combines the requested YOLO detector with Obico’s local spaghetti specialist, using full-frame and overlapping detail views. Model scores remain separate. Video and live monitoring distinguish advisory/candidate findings from a **sustained possible failure** in the same region over 3 of 5 frames. **Layers 1–3 and unknown layers are alerts only for every class**, including spaghetti. Fresh printer layer status above 3 is required to arm auto-pause with this guard enabled; later-layer auto-pause also requires both models to locate spaghetti. The original stricter pause duration, confidence, arming and freshness checks still apply.

A downloaded 35-image public test split showed 19/20 failure-labelled images flagged versus 9/20 before, with 1/15 healthy images flagged versus 0/15. This small set is not an independent accuracy guarantee. See [research, exact checkpoints, limits and reproduction](docs/DETECTION_UPGRADE.md). For a short recorded clip use **5 fps**; crop the view to the print bed to exclude old purge filament.

## Learn from future streams and videos

Open **Learning** to collect original frames locally while Live monitor or Video lab runs. Mark healthy prints/first layers, draw real defect boxes, and use the same print ID for every frame from one print. Healthy regions can be saved as separate crops. Once there are enough reviewed examples from separate prints, **Train & evaluate candidate** builds a local YOLO model and compares it against the current detector on a held-out print. A candidate must pass checks before you can select it; the app never automatically replaces the detector or arms pause. **Restore original detector** provides rollback.

[Learning workflow, dataset requirements, storage limits and validation](docs/LEARNING.md).

## LAN controls and print-file workspace

Open **[Printer](http://127.0.0.1:8765/#printer)** for common P1S controls and **[Print files](http://127.0.0.1:8765/#files)** to import sliced files, transfer to SD, select plates/AMS mappings and explicitly start a print. LAN Only + Developer Mode is required on protected firmware. Importing/sending does not start printing. Existing telemetry is retained, with reported/estimated remaining grams and spool animations driven by actual AMS activity. See the [printing workflow and limits](docs/PRINTING.md).

**Print files** also imports Cloud printer/process/material presets into persistent dropdowns, exports native Studio config bundles, and opens unsliced models in Bambu Studio. Export a sliced `.gcode.3mf` into the displayed handoff folder to import it back automatically, or use **Import sliced result** for a file saved elsewhere. Studio performs the slicing; select imported configs in Studio before exporting.

## Printer dashboard and AMS telemetry

Open **[Printer](http://127.0.0.1:8765/#printer)** for the black hardware dashboard. The Overview also includes the live AMS/material cards. The workspace theme applies to image/video inspection, learning, activity and settings.

- Four AMS slot cards per standard AMS: material/brand, reported color (including multicolor presets), active slot and remaining estimate. Open a slot for diameter, spool weight, nozzle range, RFID status, flow calibration, material preset, total length and drying profile. Empty slots and unknown estimates are distinct.
- AMS relative humidity, its separate reported level (1–5), internal temperature and remaining drying time when reported. Temperature/humidity values outside sensible sensor ranges are shown as unknown. A humidity level is never displayed as a percentage.
- Nozzle/bed temperatures and targets, progress/layers, stage, source, speed profile, fan percentages, nozzle hardware, extruder filament sensor, printer IP, Wi-Fi, SD card, chamber light, firmware/hardware versions, camera recording/timelapse and health/error reports.
- **All reported fields** expands a searchable live status table and offers JSON export. Credentials and URL user-info are removed. Unknown firmware fields remain inspectable here; raw values can include unused placeholders. The P1S has no measured chamber temperature, so its placeholder field is not presented as a temperature sensor.
- Values update from the selected MQTT connection. Local LAN telemetry is selected for this installation, using the saved printer IP; Cloud credentials remain saved. Choosing the app’s LAN connection does not change the printer’s physical LAN Only/Developer Mode settings or unlock protected controls.
- Nested AMS delta reports merge by unit/slot ID, preserving unchanged filament details. Full reported arrays replace missing/empty devices. Old data is visibly marked when printer status goes stale.

## Test an image now

1. Open **Image lab**.
2. Drop a JPEG, PNG, or WebP photo of a print; the limit is 12 MB / 20 megapixels. EXIF orientation is handled and large images are resized to fit 1920 px.
3. Set YOLO confidence and print stage, then click **Analyze image**. The Obico threshold is separate in Settings; stringing/zits are advisory.
4. Switch between the original and annotated image; save the annotated image or export the result JSON.

Image tests are separate from the live monitoring policy and **cannot issue printer commands**, even when auto-pause is armed. Photos and results appear in **Activity**. No detected defect is not a guarantee of a successful print.

`tests/fixtures/installation-check.png` is a neutral diagnostic card, not a real print or a model accuracy example.

## Test a video or live stream

Open **Video lab** and choose **Upload clip** or **Live stream**. Tests use the same local detector as Image lab and Live monitor and are completely separate from printer actions.

For a clip, drop an MP4, MOV, M4V, AVI, MKV, or WebM file, choose confidence and a sampling rate, and click **Analyze video**. Uploads are limited to **200 MB** and **10 minutes**. MP4/H.264 is the most portable input. Some older QuickTime/container/codec variants need conversion to a standard MP4 first.

For a stream, enter a direct **MJPEG HTTP(S)** or **RTSP(S)** URL, select a test duration (up to 10 minutes), and click **Start stream test**. The server reads the stream and shows the latest annotated frame while processing. A camera’s HTML dashboard URL will not work. The URL and any embedded credentials are not included in saved results. Stream connectivity still needs to be checked against your actual camera.

- Choose **0.5, 1, 2, or 5 analyzed frames per second** (uploaded short clips default to 5; stream tests to 2). Sampling may miss a short defect between selected frames. Camera crop, model input size, and CPU/MPS settings also apply.
- The result separates possible-finding frames from sustained-alert frames, with an amber/red/green clickable timeline. Timeline buttons seek the annotated review; the first 100 flagged frames are listed, with full per-frame detections in the JSON export.
- **Save annotated video** downloads an H.264 MP4 review without audio. **Export results** includes timestamps, boxes, confidence scores, and the exact sampling options. Playback is built from sampled frames; stream gaps or slow processing may shorten the review relative to wall-clock time.
- **Stop analysis** finishes a partial review. Uploaded clips are marked cancelled when stopped early; a manually stopped stream retains its inspected frames. No pause, resume, cancel-print, or arming commands are issued by video tests.
- Stop live printer monitoring before starting a video test. The app rejects simultaneous video testing and live monitoring in the same instance to avoid competition for the detector. This restriction never stops a running monitor automatically.
- The latest **five** video jobs, result JSON, latest frame, and available annotated exports are retained under `data/videos/`. Raw uploads are removed after completion, cancellation, or failure. An OS file lock prevents two app instances from testing video concurrently in the same data directory.
- Video export uses FFmpeg when installed, with an OpenCV H.264 fallback on compatible systems. On a Pi without an encoder, install FFmpeg (`sudo apt install ffmpeg`). If no H.264 encoder is available, frame preview and JSON analysis still work and the app displays an export warning.

`tests/fixtures/video-installation-check.mp4` is a three-second neutral diagnostic clip. It tests the pipeline, not model accuracy on real print failures. A successful analysis with zero flagged frames is not a guarantee of a healthy print.

## Printer control compatibility

The connected P1S reports **01.10.00.00** firmware and the signature-required authorization flag. In its current Cloud-connected mode, this app can monitor the camera and printer but **cannot pause/resume/cancel through direct MQTT**. A saved IP/access code or Bambu Cloud login does not authorize unsigned commands. The same firmware limitation is documented by [Home Assistant’s Bambu integration](https://github.com/greghesp/ha-bambulab/blob/main/docs/index.mdx) and [SimplyPrint](https://help.simplyprint.io/en/article/bambu-lab-security-firmware-authorization-control-system-update-will-i-still-be-able-to-use-simplyprint-y2uoor/).

Use Bambu Handy/Studio to control the current print. For direct controls and automatic pause through this app on protected firmware, manually enable **LAN Only + Developer Mode**, then select the local connection. That mode disconnects Bambu Cloud/Handy. The app does not change the printer’s modes or downgrade firmware. An authorized signed-command integration could provide a different path; that integration is not implemented here, and simply loading a Bambu account does not substitute for it.

The app reads firmware and the `fun` / `flag3` authorization flags, shows **MONITORING ONLY**, and blocks print commands and auto-pause arming when signatures are required. Compatible/older setups still require a real matching printer state before a pause is confirmed. MQTT delivery alone is never reported as a successful pause. Explicit command rejection is surfaced immediately; unconfirmed commands are not automatically retried. The app does not treat an unknown authorization flag as proof of supported control.

## Sign in with a Bambu Cloud account

1. Open **Settings → Bambu Cloud account** and choose **Global** (including India) or **Mainland China**, matching your Bambu account.
2. Enter your Bambu account email and password, then **Sign in to Bambu**. You can also choose **Use an email code instead**.
3. If prompted, enter the code from your email or authenticator app. Email-code resend has a 60-second cooldown. Challenges expire after 10 minutes.
4. Your account’s printers appear below. Choose **Use Cloud** to select a printer for cloud status/control, or **Import for LAN** to import its serial number and available access code for a local connection.
5. Click **Connect printer** in the connection panel below. Cloud control does not need the printer’s local IP. The printer must be online in Bambu Cloud, with cloud connectivity enabled.

The account login is sent only to Bambu’s fixed HTTPS endpoints, with certificate verification enabled. Successful login saves the account, password (if supplied), provider token and printer list in an encrypted local vault. On macOS its encryption key lives in Keychain when available; headless systems and Keychain failures use a private local key file. Verification codes and pending challenges are not persisted. App startup restores the saved login; an expired/revoked session can still require Bambu email/authenticator verification. **Sign out** stops automatic sign-in but retains the account/password. **Forget saved login** removes the Cloud vault. Imported printer settings remain until edited. An upgrade from a memory-only build needs one new sign-in to populate the vault.

The **P1S/P1P built-in camera still needs a local IP and LAN access code**, even when controls use Cloud MQTT. Use **Find printer IP** to discover the selected serial on your local network, or enter the IP manually. A missing address is also discovered when starting its camera. LAN Only mode can stay off for this local camera; Cloud controls and native camera access were verified together on this P1S. Remote Bambu Cloud video is not implemented. Images continue to be analyzed locally; account login does not upload camera frames to an AI service.

Cloud login uses the community-documented Bambu account API. Provider behavior, firmware authorization, and anti-abuse checks can change. HTTP security challenges are surfaced as errors; the app does not bypass them. If authenticator login is blocked, try the email-code option or check your account in Bambu Studio. Account login and Cloud MQTT status have been exercised on the connected P1S; pause/resume/cancel commands have not been physically tested.

## Connect your P1S / P1P over LAN

1. Put the Mac and printer on the same trusted LAN.
2. In **Settings → Printer connection**, enter the printer IP address, serial number, and **LAN access code** from the printer’s network screen. This is not your Bambu account password.
3. Save settings, then click **Connect printer**. The dashboard should show a fresh printer state, temperatures, and print progress.
4. For the built-in camera choose **P1S / P1P built-in camera**, save, then **Start monitoring**. Close competing camera viewers if the printer will not supply a stream.

The P1 camera reader preserves partial JPEG/header bytes through short TLS read pauses instead of reconnecting after every five-second gap. One complete frame has a bounded 30-second deadline, with one-second cancellation polls. Reconnect backoff resets after a connection successfully supplies frames. Camera freshness remains **10 seconds**: waiting longer for the transport never makes an old frame eligible for auto-pause, and slow packet assembly retains the first-byte timestamp. Brief reconnects show their transport state; an unavailable-camera incident is raised once its last frame is stale. Genuine reconnects are saved in Logs with their reason and retry delay.
5. During a supervised, recoverable print, check **Pause** and **Resume**. A command is reported as confirmed only when a subsequent printer state report matches the requested state. A delivered MQTT message alone does not prove the printer paused.

The LAN integration uses MQTT over TLS on **8883** and the native JPEG camera over TLS on **6000**, authenticated locally as `bblp`. The LAN connection operates independently of the optional Cloud sign-in. Newer firmware may require **LAN Only Mode + Developer Mode** for third-party local control. Menu names and firmware behavior vary; see [Bambu’s third-party integration explanation](https://blog.bambulab.com/updates-and-third-party-integration-with-bambu-connect/). Changing printer modes is a manual setup step; this app does not change firmware or printer network modes.

The printer’s local certificate is not verified by default, matching common LAN integrations. Transport is encrypted, but printer identity is not authenticated in that mode. The **Verify printer TLS certificate** option requires a certificate trusted by Python’s CA store with a matching hostname. Keep printer connections on your trusted LAN.

## External cameras

Camera selection is independent of printer control. An external camera still uses the P1S MQTT connection for pause/resume/cancel and print status.

| Source | Configuration | Continues if the dashboard closes? |
| --- | --- | --- |
| P1S/P1P built-in | Printer IP + LAN code; native port 6000 stream | Yes, while server/machine runs |
| External USB | Webcam on the server machine; device index 0, 1, 2… | Yes |
| Browser camera | Click **Allow & list webcams**, select a device, save the source, start monitoring | No; tab must stay open and active enough to send frames |
| HTTP snapshot | An HTTP(S) endpoint returning an image, e.g. `http://CAMERA/snapshot.jpg` | Yes |
| MJPEG / RTSP | A direct stream URL, e.g. `http://CAMERA:8080/video` or `rtsp://CAMERA:554/stream1` | Yes |

Camera URLs are examples; use the actual endpoints documented by your camera. An IP camera’s HTML dashboard is not a stream. On macOS, USB capture may require granting camera access to the terminal or Python host application in System Settings → Privacy & Security → Camera. Browser camera access is requested by the browser itself. No microphone is used.

For HTTP snapshots the server fetches one image per second. Stream and USB capture drain frames separately from inference so old frames do not build up in an inference queue. RTSP/MJPEG support depends on the codec supported by the installed OpenCV/FFmpeg build. Snapshot redirects are intentionally not followed; enter the final image URL directly.

## Auto-pause behavior

Monitoring starts **disarmed**, including after restarting the server. First verify your camera and manual controls, then arm from **Live monitor** while the printer reports **RUNNING**. Defaults:

- Display detections at confidence ≥ **55%**.
- Allow only **spaghetti** to trigger automatic pause, at confidence ≥ **75%**.
- Require the same class in at least **3 consecutive analyzed frames**, spanning at least **5 seconds**. With a 2-second interval this normally means at least 4 frames.
- Allow a **15-second warm-up** after starting or arming. Warm-up frames do not count toward the streak.
- Require fresh captured frames and analysis, and printer status less than 30 seconds old.
- Send one pause attempt, record the snapshot/outcome, and disarm. Never resume or cancel automatically.

Missing detections, a class change, or a large frame gap reset the evidence streak. A camera or printer outage disarms auto-pause; reconnecting does not re-arm it. A stopped or changed monitoring session invalidates an automatic command that has not yet been sent. An already-sent command cannot be withdrawn. If a pause cannot be confirmed, inspect the printer and use its own controls.

**Acknowledge alert** clears the latched incident and starts a new warm-up. With Always auto-arm enabled, it arms again when ready; otherwise it stays disarmed. Manual resume requires inspecting the print and deliberately choosing Resume. Stringing and blobs can be added as pause classes, but the model card reports weaker performance on these subtle defects.

Settings also support CPU / Apple MPS selection, input size (320/416/640), interval, and a normalized inspection crop. Crop coordinates are percentages of the displayed image: left/top/right/bottom. The crop applies to both live and uploaded image analysis. Edits save automatically while monitoring is stopped. Connect and Start flush pending edits first. Camera/detection-only edits keep the printer connection. The saved printer connects automatically on launch and retries after connection failures; MQTT keeps a read-only status refresh running every 20 seconds. Normal P1S delta reports keep an already-known state fresh for up to two minutes between explicit state reports. No stale report enables controls. Built-in, USB and network cameras can start automatically on launch after login/model loading; you can turn either preference off. A deliberate Stop stays stopped for that server session, and automatic pause always starts disarmed.

The model detects three visual failure classes. It is not a general printer fault detector, smoke/fire alarm, thermal protection system, first-layer adhesion guarantee, or replacement for printer safety features. Lighting, camera angle, filament color, motion blur, and normal print geometry affect results. Tune against your own healthy and failed print photos and use supervised prints before relying on pause automation.

## Local data and access

- `data/settings.json`: persistent IP, serial, access code, camera URL/device and detection settings, permission `0600` inside a `0700` data directory. The access code is masked in API responses; camera URLs may contain credentials and remain in this private file.
- `data/credentials.enc`: encrypted Cloud account/password/token cache, permission `0600`. The encryption key uses macOS Keychain; the fallback `credentials.key` is private (`0600`) and must stay with the vault. Do not copy either file into public exports. `PRINTWATCH_CREDENTIAL_BACKEND=file` selects the file backend for headless/testing use.
- `data/events.sqlite3` and `data/images/`: the latest **250 events**, with corresponding incident/test JPEGs; older events and their images are removed together. Camera frames are kept in memory between incidents, not continuously recorded.
- **Activity → Export activity**: export retained events and detection payloads as JSON.
- Sound and desktop notifications are optional, browser-based alerts. They require the dashboard to remain open. Server-side detection continues for non-browser sources.
- The server binds only to `127.0.0.1`. Host checks and same-origin mutation checks protect the local control API; it is not a multi-user authenticated service. Do not expose it directly to the public internet.
- `PRINTWATCH_DATA=/path/to/private/data ./run.sh` selects another data directory. `PRINTWATCH_PORT=8766 ./run.sh` selects another local port.

To use the app from another machine later, keep the server on loopback and use SSH forwarding, as shown in [the Raspberry Pi guide](docs/RASPBERRY_PI.md).

## Development and verification

```bash
.venv/bin/python -m pytest -q
node --check app/static/app.js
node --check app/static/cloud.js
node --check app/static/video.js
.venv/bin/python scripts/smoke_test.py
```

Automated tests exercise temporal confirmation, confidence/class filtering, stale camera/printer handling, one-pause latching, MQTT acknowledgement semantics, image-test isolation, settings validation, and local API request restrictions. The smoke test uses the real pinned checkpoint with an in-process HTTP client. The P1S native camera and MacBook Air webcam have both returned real frames on this Mac. Physical pause/resume/cancel behavior remains untested; no print-control commands were issued during camera verification.

The backend is FastAPI + Ultralytics/PyTorch + Paho MQTT. The dashboard is static HTML/CSS/JavaScript with no frontend build step or external CDN. `uv.lock` pins dependencies. Linux uses the official PyTorch CPU index rather than CUDA packages.

See [research and model notes](docs/RESEARCH.md), [troubleshooting](docs/TROUBLESHOOTING.md), and [Raspberry Pi migration](docs/RASPBERRY_PI.md).

## License

Project source is provided under **AGPL-3.0**; see `LICENSE`. The Hugging Face model card declares MIT for its checkpoint, while the Ultralytics runtime has its own AGPL / enterprise licensing. This project uses the open-source runtime and does not require a paid inference service. See [third-party notices](NOTICE.md) and [Ultralytics licensing](https://www.ultralytics.com/license).


### Current print preview and automatic arming

The dashboard automatically follows the current file. It uses a matching local model or reads the current file’s embedded slicer image from printer SD storage using the saved IP/access code. A sliced file without mesh geometry displays its real plate image. STL/OBJ/project 3MF files support interactive 3D preview. Missing or ambiguous printer files retry automatically; no unrelated file is selected.

Settings → **Always auto-arm** is saved immediately and defaults to **on**. Arming waits for fresh monitoring, analysis, a running printer and the existing layer/control guards. Turning it off disarms automatic protection and allows manual arming. A pause attempt stays latched until acknowledgment or a new print; resuming the same job does not clear it.

### Gemini chat

The sidebar now includes **Gemini chat**. Save your Gemini API key there, choose a model, and ask about current reports or request printer controls. Credentials stay encrypted locally. Camera frames are sent only when explicitly attached; continuous detection remains local. See [Gemini setup and behavior](docs/GEMINI.md).

### Errors and notifications

**Errors** in the sidebar shows readable Bambu HMS/print faults, official troubleshooting links, application errors and persistent incident history. New faults can show popups, sounds and desktop alerts. Code lookup works offline without Gemini. See [Errors & diagnostics](docs/ERRORS.md).

### Previous part left on the bed

Enable **Settings → Bed not cleared guard** and capture an empty-bed reference with the full plate visible. It performs one check at each new print start: before dispatch for local starts, or during early preparation for external starts. It stays idle after completion and during normal printing, and never starts a delayed check once the purge/first-layer boundary may have been reached. Occupied/uncertain local starts are blocked; external starts get one early pause attempt when permitted. Choose manual resume (default) or optional verified-clear auto-resume while this guard owns the pause. See [setup and limits](docs/BED_GUARD.md).

### Saved action history

Open **Logs → Automation** to see when a trigger occurred, why it ran, whether a command was requested and whether the printer confirmed it. Expand **Why, evidence & outcome** for the print filename, layer/progress, state at the trigger, confidence threshold, matching-frame count, sustained duration, bed comparison or restored-progress evidence. Trigger/request/result entries share a correlation identifier in exported details. Detection-only findings explicitly record why no command was sent. Monitoring/arming changes and manual device/print commands are included too.

History and event snapshots are stored locally across restarts. New entries no longer delete older entries at the former 250-entry limit; the Logs page provides pagination, date/source/outcome filters, search, and a full JSON export. Existing retained entries remain available, but evidence that was never captured or entries already deleted by the old retention limit cannot be reconstructed. New event text/payloads are scrubbed of saved access codes, API keys, account details, camera credentials and private paths before storage; older entries are scrubbed when displayed/exported. History reads/exports never send printer commands. If local logging fails, the Errors center reports `PW_HISTORY_STORAGE`; logging cannot prevent a safety pause or introduce retries.

### Automatic chamber lighting

In **Settings → Chamber light**, enable **Keep chamber light on while printing**. This opt-in toggle saves immediately and stays saved across app/printer restarts. It turns the light on during preparation, printing or a paused/recovering job whenever a fresh printer report explicitly says the chamber light is off. It operates independently of camera monitoring and failure auto-pause. No light command is sent while the printer is idle/finished or while light state is unknown/stale. It leaves the light at its current state when a print finishes or the toggle is disabled.

Requests are rate-limited to once per 15 seconds if the printer continues to report off; failed requests back off for 60 seconds. A fresh connection after a power interruption is checked immediately. Existing print-control actions take priority, and lighting does not disarm failure protection. The panel waits for a reported on state instead of treating MQTT delivery as confirmation. Automatic lighting actions appear in **Logs → Automation → Chamber lighting**.

### Auto-resume after a power interruption

Enable **Settings → Power interruption recovery** to remember the running job and send Bambu Studio’s standard power-loss Resume after the same interrupted print is restored. A cold nozzle and zero heater targets are valid before firmware reheating. If fresh reports still confirm the same power-loss pause after the saved delay, retry the same Resume, up to the saved total limit: defaults are **180 seconds (3 minutes)** and **3 total attempts**. Running, reheating or recovery in progress waits without another Resume. Attempts and waiting times survive app restarts; manual pauses, unrelated print errors and changed jobs stop retries. Active HMS faults hold recovery; freshly cleared HMS allows the usual recovery checks to continue. No heater, movement or custom pause command is added. Settings/dashboard show attempt count, next-check countdown and blockers. See [readiness checks and limits](docs/POWER_RECOVERY.md) and [Studio protocol research](docs/BAMBU_STUDIO_RECOVERY.md).

### Customize the dashboard

Choose **Customize** at the top of the dashboard. Drag a card by its handle, resize from its bottom-right corner, or use **Cards & options** to set a title, width, height and visibility. Arrow buttons and keyboard arrows on a drag handle move cards without dragging. Nine presets provide starting points: **Control room**, **Camera focus**, **Essentials**, **Print desk**, **Detection watch**, **Filament bench**, **Diagnostics**, **Wall display** and **Quiet desk**. Adjust spacing and page width; undo/redo changes; or import/export a layout-only JSON file. **Save layout** remembers the arrangement on this Mac across browser/app restarts. **Cancel** restores the saved layout. Hidden cards remain available in Cards & options, and hiding a card does not disable monitoring or automation. Error notifications remain outside the configurable grid.

### Printwatch control room theme

The topbar **Appearance** button offers six palettes: **Ink** (true black and silver, the default), **Carbon** (warm charcoal and clay), **Graphite** (grey and chalk), **Slate** (cool charcoal and ice blue), **Olive** (earth grey and muted green), and **Device Console** (black and amber with a dedicated device layout). Four independent type pairings are available: **Studio** (Manrope headings, IBM Plex Sans text; the default), **Technical** (IBM Plex Sans), **Geometric** (Space Grotesk headings, IBM Plex Sans text) and **Native** (system fonts). Fonts and licenses are bundled locally, with no external font service. Theme and type choices apply immediately, persist in this browser and sync between open tabs. A reset restores display preferences only. If browser storage is unavailable, the picker reports that its choices could not be saved.

The standard dashboard gives the actual print/model a full-width first row; existing custom card arrangements remain intact. All printer data, monitoring, confirmation flows and saved connections use the same backend and handlers. No sample geometry or simulated telemetry is inserted into the working app.

Use **⌘K / Ctrl+K** for quick navigation to any page or common control section. Exact page-name matches rank first. Appearance also offers compact navigation and reduced motion, stored in this browser. Smaller screens use a navigation drawer with every page and the notification bell available. The real model preview includes optional wireframe and reset controls when mesh geometry is present; slicer-image previews keep their existing behavior.

### Device Console layout

Choose **Appearance → Device Console**, or open `http://127.0.0.1:8765/?theme=console#monitor`. The camera and a compact current-file preview sit on the left; the thermal rail, circular XY control, bed/extruder controls and AMS diagram sit on the right. Prepare/Preview/Device/Queue/Calibration links lead to the existing workflows. Temperatures, speed and cooling have compact dialogs. All actions delegate to the original control buttons and their existing validations; changing the theme or selecting a filament slot sends no printer command. Axis/home movement remains locked during a print, and extrusion still requires an idle printer and a sufficiently hot nozzle.

The AMS diagram uses reported slots, material colours, humidity and remaining estimates. Flow animation follows fresh reported feeding/loading/unloading state; unloading reverses the flow. Stale or idle reports stop the animation, and reduced-motion preferences are respected. Unknown quantities remain unavailable. The original camera/model widgets are reused rather than starting a second stream or renderer. Extra telemetry/protection cards remain below the console. Switching to another theme restores the saved dashboard arrangement; editing its layout temporarily returns the widgets to the regular editor. This is a static frontend change and needs no backend restart.

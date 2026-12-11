# Frontend integration audit

Audited for the Reference V2 redesign on 2026-11-06. The Python backend, MQTT implementation, credentials and device behavior are retained unchanged. This document describes the existing integration contract, not proposed endpoints.

## Architecture and integration

FastAPI serves the buildless HTML/CSS/JavaScript frontend under `/` and `/static`. The browser uses the existing global `api()` client and `currentState`/`renderState()` state flow in `app.js`. Read-only state is polled; the browser has no MQTT or WebSocket connection. Do not introduce a second state-polling loop for the redesign.

Mutations carry `X-Printwatch-Request: 1`; JSON bodies also use `Content-Type: application/json`. The middleware restricts hosts/origins and returns sanitized validation errors. Existing `api()`, `withBusy()`, confirmations, settings revision handling and toasts should remain in use. Settings saves are partial merges, retaining blank saved access-code fields for the same printer. Changes can be refused while live monitoring is running.

`Monitor` owns the detector/ensemble, camera, temporal policy, printer, Cloud account, file library, presets, Studio export watcher, reviewed examples, training and event store. Printer MQTT uses TLS 8883, `bblp` + saved LAN code locally, or the account broker/credentials in Cloud mode. Existing topics are `device/{serial}/report` and `device/{serial}/request`. The backend periodically requests status and merges reported updates. Browser code must never create MQTT topics or independently publish commands.

## Existing API map

| Feature | Existing endpoints | Frontend contract |
| --- | --- | --- |
| Live state/settings | `GET /api/state`, `PUT /api/settings` | Full normalized state; partial settings merge. |
| Connection | `POST /api/printer/connect`, `POST /api/camera/discover` | Reconnect saved printer; discover/save configured printer IP. |
| Basic controls | `POST /api/printer/command` | `{action: pause|resume|stop|light_on|light_off}`. Pause/resume/stop wait for reported target state. |
| Advanced controls | `POST /api/printer/control` | Typed `DeviceControl`: nozzle, bed, fan, speed, jog, home, extrude, load, unload, rfid, filament, recording, timelapse, ams_options, nozzle_hardware. Preserve ranges and idle/warm-nozzle guards. |
| Monitor | `POST /api/monitor/{start|stop|arm|disarm|reset}` | Returns current state. Starting/resetting/disarming are distinct actions; arming requires explicit existing confirmation. |
| Camera | `GET /api/frame.jpg`, `GET /api/live.mjpg`, `POST /api/camera/frame` | Annotated JPEG or MJPEG from current analysis. Browser webcam uploads frames through the existing path; native P1S/USB/URL workers stay server-side. |
| Image inspection | `POST /api/test-image` | Multipart file, confidence, stage; annotated result/image URL. Tests never control printer. |
| Events/logs | `GET /api/events`, `GET /api/events/export`, `GET /api/images/{id}.jpg` | Event ID/time/kind/title/detail/image/payload; retained event store is capped at 250. |
| Cloud account | `GET /api/cloud/status`; `POST /api/cloud/login`, `/verify`, `/resend`, `/logout`, `/forget`, `/printers/refresh`, `/printers/select` | Keep saved-account/challenge flow. LAN operation does not require account login. Never expose saved tokens/passwords. |
| File library | `GET /api/print-files`, `POST /api/print-files/import`, `DELETE /api/print-files/{id}`, `GET /api/print-files/{id}/download` | Local records plus transfer state. Import classifies unsliced supported models vs sliced plates; 512 MB/file, 50 files/2 GB library. |
| Printer storage/print start | `POST /api/print-files/{id}/send`, `/start`; `GET /api/printer/sd-files`; `POST /api/printer/sd-files/import` | Explicit separate transfer/start. Start body requires `confirm: "START PRINT"`, plate, print options and AMS mapping. Unique FTPS SD cache names. No SD delete API. |
| Cloud/local presets | `GET /api/cloud/presets`; `POST /api/cloud/presets/import`; `GET /api/presets`, `/presets/{id}`, `/presets/bundle`; `PUT /api/presets/selection` | Printer/process/filament dropdowns and private persisted copies; bundle is native `.bbscfg`. Cloud imports are read-only. |
| Bambu Studio handoff | `GET /api/slicer`; `POST /api/slicer/{id}/{open|folder|stop|result}` | Open model in installed Studio, show app-owned export folder, watch completed sliced 3MF results, manually attach a sliced result. This is not in-app slicing. |
| Video lab | `GET /api/videos`; `POST /api/videos/upload`, `/stream`; `GET /api/videos/{id}`, `/{id}/result`, `/{id}/preview.jpg`, `/{id}/annotated.mp4`; `POST /api/videos/{id}/stop` | Existing progress, timeline and preview/results. Stop live monitoring/training as required before video test. Video/stream tests never actuate printer. |
| Learning | `GET /api/learning`, `/examples`, `/examples/{id}/image.jpg`, `/export`; `PUT /api/learning/settings`, `/examples/{id}`; `POST /api/learning/capture`, `/upload`, `/examples/{id}/crop`, `/train`, `/models/{version}/activate`, `/models/{version}/cancel` | Human labels/boxes, healthy crops, profile-specific dataset, local training/validation, activation/rollback. Predictions never become labels automatically. |

## State shape and truthful presentation

`/api/state` returns `settings`, `model`, `monitor`, `camera`, `printer`, `result`, `cloud`.

- `monitor`: running, armed, started_at, frame_count, result_age_seconds, error, policy, action_in_progress. **started_at is the monitoring session start, not print start.**
- `camera`: kind, frame_age_seconds, fresh, error, permission, resolution. Show reported resolution only; no FPS/network bitrate is exposed.
- `printer`: connected/fresh, mode, state/progress/remaining_minutes/filename, nozzle/bed actuals/targets, layer/layer_fresh/total_layers, error, MQTT reason/error kind, control, telemetry. State validity is mandatory; show stale data as stale.
- `control`: blocked, manual_allowed, signature_required, evidence, firmware, state, reason, last_error. `manual_allowed` does **not** prove Developer Mode is on. P1S can omit the explicit `fun` authorization field. In that case the correct developer-mode display is “Not reported”; manual actions remain available with fresh LAN status.
- `telemetry`: AMS units/slots/external spool/current/target/motion; fans; speed; stage; hardware; health; camera; upgrade; sanitized `reported` and `reported_info`. Raw sections are **merged reported state**, not a packet capture or MQTT log.
- AMS slots already distinguish present/empty/unknown, reported vs estimated remaining grams, active slot, RFID/material metadata and loading/unloading/feeding motion. Preserve those distinctions.
- P1S chamber temperature is intentionally unavailable: no measured chamber sensor. CPU load, ping, network transfer rates, SD free/total capacity, 3D preview/thumbnail and print queue are not exposed. Omit or label unavailable. Do not use reference-image numbers.
- Print files may include per-plate estimated weight/time and material records. Only associate that metadata with the correct selected file/plate; do not assume it describes the live job. No thumbnail endpoint exists.
- Frontend temperature history can be a bounded series of actually observed fresh samples, labeled as collected since this page opened. Do not imply server-side historical records.
- Calibration is limited to existing print-start vibration/bed-level options and supported device configuration; no standalone full-calibration API exists.

## Auto-pause diagnosis

Read-only observation during audit: live monitoring and auto-pause were **already armed**, camera/analysis/printer status were fresh, printer was RUNNING at layer 174, temporal policy was in `later` stage, and `pause_blocked` was false. No arming blocker was present at that time. The audit did not arm, alter settings or issue printer commands. A historical `control.last_error` about MQTT delivery was present but did not block current arming.

Backend arming prerequisites: running monitor; fresh camera; analyzed frame within 10 seconds; fresh printer state RUNNING; no explicit blocked authorization; if first-layer guard enabled, fresh layer above 3; no action in progress; at least one pause class configured. Frontend currently disables the arm button for most of these, but its tooltip omits the stopped-monitor/no-fresh-analysis reason. The redesign should show an explicit reason beside the button, using existing state only.

Frontend development does not require a server restart. The current printer can be printing and auto-pause armed; preserve that live runtime while changing static files. Do not exercise physical printer operations as UI QA.

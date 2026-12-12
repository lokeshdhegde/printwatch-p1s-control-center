# P1S Controller frontend

The V2 redesign preserves the existing buildless HTML/JS frontend and all Python, MQTT, camera, detection, settings and file-management behavior. The backend audit and endpoint map is in [FRONTEND_API_MAP.md](FRONTEND_API_MAP.md).

## Workspace

- **Dashboard:** active/last-reported print, actual camera frame, temperature observations, fans, compact AMS, print metadata, existing quick controls, device health, failure signals, auto-pause readiness and recent activity.
- **Print Queue:** prepared sliced files from the existing local library, with explicit review/start in Files & Storage. There is no automatic scheduling or new queue backend.
- **Files & Storage:** original imports, sliced-plate preparation, SD transfer/browser, Cloud preset imports and Bambu Studio handoff.
- **Controls:** original temperature/speed/fan controls, movement/extrusion and AMS operations, with the original state/temperature guards.
- **AMS / Filament:** full existing spool/environment details and actual reported activity animations.
- **Device & Calibration:** existing hardware, firmware, health, camera/storage and installed-nozzle configuration. Print calibration options remain in file preparation.
- **Developer Tools:** sanitized merged status/JSON search, existing report/request topics, bounded API request timing metadata and existing event logs. This is not a raw MQTT packet recorder.
- **Logs, Network and Settings:** existing event history and configuration plus a connection summary. All original forms and saved credentials are retained.
- **Image lab, Video lab and Learning:** all existing detection/training workflows remain available.

## Data and presentation

The compact black/charcoal design uses violet accents and locally bundled Lucide icons with their upstream license. Desktop and mobile share the same state client and API calls. No remote fonts, mandatory Cloud services or new runtime packages are introduced.

Temperature history consists only of bounded observations collected while this browser tab is open; missing/stale data creates gaps. Snapshot downloads require a fresh analyzed camera frame. Fullscreen expands the same live camera stage across the browser viewport, with a close control, Escape key and keyboard focus handling. Unsupported print thumbnails, camera FPS, CPU usage, transfer rates, printer ping, SD capacity and measured P1S chamber temperature are omitted or marked unavailable. Last-reported values remain distinct from live values. Developer Mode is labeled unreported when the backend does not supply its explicit authorization field.

The arming explanation mirrors the backend's existing conditions and does not arm or disarm the printer. Existing confirmation dialogs and command handlers are reused.

## Verification

- Every original DOM ID and all four original forms were preserved; no duplicate IDs.
- All 28 Python backend files match their pre-redesign hashes.
- All 180 existing isolated tests passed, with printer/network/Studio operations mocked by the existing suite.
- Desktop and mobile navigation, layout overflow, JSON filtering and disconnected rendering were checked in the browser.
- No physical printer commands, account/connection changes or server restart were performed for the redesign.


## Preview and automatic arming follow-up

This follow-up extends the backend with read-only current-file thumbnail retrieval and a persisted live auto-arm preference. The original redesign-only backend hash comparison above describes the earlier redesign checkpoint. The current dashboard automatically follows the printer file, with local interactive geometry where available and actual slicer thumbnails for meshless sliced files. Three.js r180 and loaders are bundled locally with licenses.

Always auto-arm defaults on, retains all freshness/layer/control/warm-up guards, and does not retry a latched pause attempt on the same job. Settings can disable it without stopping the camera. Targeted isolated API, archive-range, arming and one-attempt tests passed; no physical printer control or further manual model-preview checks were performed for this follow-up.

## Carbon Signal — selected concept 1

Carbon Signal adds the selected matte black / amber device workspace as its own theme. Appearance offers Carbon Signal, Liquid Glass and Ink. Retired palettes fall back to Carbon Signal. The selected design is activated once when this release is first opened; later appearance choices are respected. Font, motion/navigation preferences and saved dashboard layouts remain intact.

The Studio-style workspace reuses the real camera, print preview and control handlers. It does not start a second camera feed or create a second printer connection. Live AMS animations use reported activity and stop when telemetry is stale. Unknown remaining amounts, chamber sensors and device preferences stay unknown.

Filament & AMS settings is available directly from the device dashboard and AMS page. Its dialog temporarily moves the original Controls form and restores it on close; there are no duplicate inputs or alternate command paths. It includes load/unload, standard RFID re-read, material/color/preset/nozzle-range editing, insertion/startup RFID preferences, remaining estimation and Auto-refill. RFID availability explains idle, toolhead-filament sensor and AMS-busy restrictions. Opening settings and selecting a spool send no printer command.

Hardware/UI testing is left to the user. Verification for this update uses static checks and isolated mocked control tests, with no printer-command tests on the connected device.


### Studio arrangement correction

Carbon Signal now defaults to its own Studio arrangement independently of previously saved card sizes/order. The Studio / Custom selector restores the saved grid explicitly rather than silently substituting it for the selected design. The original custom configuration is not overwritten by viewing Studio.

Camera/current print and control/AMS use independent left/right column wrappers. The lower row uses the original temperature, protection and activity cards. Extra diagnostics and safeguards are grouped under More printer details; redundant AMS/fan/quick summaries stay out of the Studio arrangement. Custom mode and the layout editor retain all original cards. Saving a customized Signal layout selects Custom mode; canceling returns to the selected arrangement. These changes are presentation-only and do not require a server or printer reconnect.

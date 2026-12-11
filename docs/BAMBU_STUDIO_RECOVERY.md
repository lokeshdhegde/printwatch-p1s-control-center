# Bambu Studio recovery protocol research

Checked the installed `/Applications/BambuStudio.app` on 10 November 2026. Its `Info.plist` reports **02.08.02.61**. Bundled `Contents/Resources/hms/hms_action_*.json` tables associate `03008007` with actions 2 and 5; the matching source names these Resume Printing and Stop Printing.

| Studio action | Payload fields |
| --- | --- |
| Ordinary task Resume | `command=resume`, `param=""`, sequence ID |
| Error-dialog Resume | `command=resume`, decimal error string in `err`, `param=reserve`, `job_id`, sequence ID |

Sources pinned to the installed version:

- [Error actions](https://github.com/bambulab/BambuStudio/blob/v02.08.02.61/resources/hms/hms_action_093.json): default power-loss mapping.
- [DeviceErrorDialog.hpp](https://github.com/bambulab/BambuStudio/blob/v02.08.02.61/src/slic3r/GUI/DeviceErrorDialog.hpp): action identifiers.
- [DeviceErrorDialog.cpp](https://github.com/bambulab/BambuStudio/blob/v02.08.02.61/src/slic3r/GUI/DeviceErrorDialog.cpp): Resume calls `command_hms_resume` with the active error and job ID.
- [DeviceManager.cpp](https://github.com/bambulab/BambuStudio/blob/v02.08.02.61/src/slic3r/GUI/DeviceManager.cpp): constructs the error-specific and ordinary payloads. Job ID resets to an empty string and can subsequently come from reports. Neither resume method injects heater G-code or requires a hot nozzle.

Printwatch previously used plain Resume for automatic recovery. This was a concrete protocol mismatch; old logs cannot prove whether it caused the reported 75 °C incident. The correction follows the error-specific request, removes the mistaken preheating requirement and verifies heating/progress afterward. Printwatch’s readiness checks and bounded retry automation are app behavior, not claims about Studio. Each eligible retry uses the same standard Resume action after a delay and fresh reports showing that the same power-loss pause remains; it adds no heater, motion or custom pause command. Reheating or recovery in progress is observed without another Resume.

Application resources and source were inspected without operating Studio or sending physical printer commands. Wire payloads and state transitions are tested using synthetic reports and mocked publication.

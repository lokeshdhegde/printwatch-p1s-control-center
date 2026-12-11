# AMS controls and Bambu Studio parity

The dashboard uses typed commands from Bambu Studio's `v02.08.02.61` implementation. Opening the dashboard or its settings does not issue filament commands. Apply, load, unload and RFID re-read are explicit user actions.

## Filament re-read

Studio's **Read filament information** operation is a physical RFID scan. The AMS may roll the spool during reading. It only identifies RFID-equipped filament; it does not identify an arbitrary third-party material from its appearance.

The app requires an idle/finished/stopped printer, a populated selected slot, no other active AMS read/change, and a reported empty toolhead. Unknown extruder-sensor state does not count as empty. This follows Studio's instruction to unload filament before re-reading it.

The command matches the protocol reported by the printer:

- Legacy P1 protocol: `gcode_line` with Studio's bounded `M620 R<tray index>` command.
- New AMS/printer protocol: `ams_get_rfid` with the selected `ams_id` and zero-based `slot_id`.

The app does not invent a separate **respool** motor command. Load/unload and the spool rotation during an RFID scan remain firmware-managed operations. Physically transferring filament onto another spool requires a separate respooling setup.

## AMS preferences

The three reading preferences map to `ams_user_setting`, using `ams_id: -1` (all AMS units), exactly as Studio does:

| App setting | Command field | Report field |
| --- | --- | --- |
| Read at startup | `startup_read_option` | `ams.power_on_flag` |
| Read on insertion | `tray_read_option` | `ams.insert_flag` |
| Update remaining capacity | `calibrate_remain_flag` | `ams.calibrate_remain_flag`, or `home_flag` bit 7 |

Missing preferences remain unknown in the UI. A partial change merges unchanged values only from fresh reported preferences; if one is unknown, the user must choose all three before applying. This prevents a hidden default from turning another setting on or off.

**Auto-refill** is a separate explicit `print_option` with `auto_switch_filament`. Its legacy reported value is `home_flag` bit 10. It enables firmware selection of a compatible backup filament; it does not immediately load or move a spool.

With the complete new-protocol `cfg/fun/aux/stat` signature, the hex `cfg` bits are insertion 0, startup 1, remaining 17 and auto-refill 18. The normalized report does not substitute unchecked for a missing flag.

Remaining grams use a valid positive firmware `remain_g` first. Percentage-based grams require an RFID spool, explicitly enabled remaining-capacity updates, a valid percentage and the original net filament mass. Zero or invalid mass is unavailable, matching Studio. A valid `0%` report stays visible as an unverified estimate; it never determines whether a slot is empty. Slot presence and feeding continue to follow the printer sensors/activity. The original net mass excludes the spool itself and is not a current scale measurement. Both dashboard and AMS detail cards share the same display rules, and normalized status/notes also reach Gemini.

## Sources

- [Studio command payloads and legacy/new settings parsing — DeviceManager.cpp](https://github.com/bambulab/BambuStudio/blob/v02.08.02.61/src/slic3r/GUI/DeviceManager.cpp)
- [Studio toolhead interlock and protocol selection — StatusPanel.cpp, on_ams_refresh_rfid](https://github.com/bambulab/BambuStudio/blob/v02.08.02.61/src/slic3r/GUI/StatusPanel.cpp)
- [Studio preference names and explanations — AMSSetting.cpp](https://github.com/bambulab/BambuStudio/blob/v02.08.02.61/src/slic3r/GUI/AMSSetting.cpp)
- [Studio AMS flags and remaining-weight parser — DevFilaSystem.cpp](https://github.com/bambulab/BambuStudio/blob/v02.08.02.61/src/slic3r/GUI/DeviceCore/DevFilaSystem.cpp)

Validation uses mocked protocol/state tests; no hardware commands are sent by the test suite.


The zero-mass validity and RFID/estimation guards follow [AMSItem.cpp](https://github.com/bambulab/BambuStudio/blob/v02.08.02.61/src/slic3r/GUI/Widgets/AMSItem.cpp) and [DevFilaSystem.cpp](https://github.com/bambulab/BambuStudio/blob/v02.08.02.61/src/slic3r/GUI/DeviceCore/DevFilaSystem.cpp). No positive remaining mass is reconstructed from a 0% report.

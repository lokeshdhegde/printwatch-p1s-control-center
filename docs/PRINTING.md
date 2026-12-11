# LAN printer workspace

The Printer page includes the existing telemetry plus common P1S device controls: temperature targets, part/auxiliary/chamber fans, speed profiles, bounded XYZ jogging and homing, warm-nozzle extrusion/retraction, AMS load/unload/RFID/profile preferences, recording/timelapse, chamber light and installed-nozzle configuration. P1S does not have the X1's Lidar controls. Models are handed off to Bambu Studio for slicing on this Mac.

Physical controls and file transfers require a fresh **Local LAN** connection. On protected P1 firmware, manually enable **LAN Only + Developer Mode** on the printer and keep its saved access code current. The explicit `print.fun` signing bit is respected when present. P1S firmware can omit that field; manual LAN actions remain available and their result is checked against printer status. `flag3` bit 16 is a filament-assist capability, not an authorization gate. The app does not change network modes, firmware or access-code settings.

## Print files

1. Open **Print files → Import print file**. Already-sliced `.gcode.3mf` / `.3mf` and plain `.gcode` go straight to the library. STL, unsliced 3MF, OBJ, STEP/STP and plain AMF models open in the installed Bambu Studio app. The local library permits 50 files / 2 GB total, with 512 MB per file.
2. For a model, slice for the P1S/P1P and installed nozzle in Studio, then **export the sliced plate** as `.gcode.3mf` to the dedicated export folder shown in Printwatch. **Open export folder** opens the model's handoff folder, which contains its `exports` subfolder. Complete sliced 3MF files are imported automatically and linked to the source model. Use **Import sliced result** for exports saved elsewhere or for plain G-code. Select **Prepare sliced result** to continue. The app inspects sliced plates, material/weight/time metadata, printer model and nozzle size.
3. Select a file and plate. Choose build-plate type, bed leveling, vibration calibration, timelapse and AMS mapping. P1S automatic Lidar flow calibration is not offered.
4. **Send to printer** transfers a uniquely named copy into the SD `cache` folder using implicit FTPS on port 990 and the saved LAN code. Transfer progress is shown, and SD file size is checked. Sending never starts a print.
5. With the correct plate/material selected and the bed clear, press **Start selected plate** and review the print dialog. Start is blocked while another print is active, when the selected printer differs from the transfer target, or when a known model/nozzle mismatch is found. Automatic pause stays disarmed.
6. **Browse SD card** opens the printer storage folders exposed over LAN. Import a 3MF or G-code file to inspect its local plate metadata and prepare it for printing. Removing a local library file does not delete the printer's SD copy.

A delivered command is not claimed as a completed action. Status-confirmed target changes are labeled confirmed; other actions remain requests until the printer reports their result. Physical actions are not automatically retried.

**Remember these print options** saves defaults locally. Settings JSON import/export is available on the Settings page. Existing credentials remain in the private settings/vault when importing a profile with blank masked credential fields for the same printer.

## Cloud slicer presets

On **Print files**, press **Refresh Cloud presets** using the account already saved in Settings. Printer profiles, print processes and filament/material user presets appear in separate dropdowns. **Import selected presets** downloads their settings and user-preset parents, preserves built-in inheritance, and saves the selections privately under `data/presets`. Imported copies remain available offline and after restarting. Refreshing/importing only reads Cloud; it never edits or deletes Cloud presets.

**Download Studio configs** exports a native `.bbscfg` config bundle. A copy of the selected bundle is also placed alongside each model when it is opened in Studio. In Studio use **File → Import → Import Configs**, choose the bundle, then select the imported presets before slicing. Built-in parents come from Studio's installed profile library; enable/install the matching printer profiles there if a parent is unavailable. Changing these dropdowns does not rewrite an already-sliced file.

Only the app-owned `data/studio-jobs/<model-id>/exports` directories are watched, with at most 20 active handoffs. Watching resumes after restarting Printwatch. Source models, bundle copies and exports stay in those private handoff folders; **Stop watching folder** leaves their files intact. Automatic import accepts completed sliced 3MF archives and never transfers or starts them. Opening Studio is available on macOS; on a future Pi installation, download the source model, slice on your desktop and import the result.

The preset API/response format follows the maintainer's [Bambu preset sync research](https://github.com/maziggy/bambuddy/blob/main/docs/bambu_lab_preset_sync_api.md). Studio's [JSON loader](https://github.com/bambulab/BambuStudio/blob/master/src/libslic3r/Config.cpp) accepts the Cloud's serialized option strings, and its [preset importer](https://github.com/bambulab/BambuStudio/blob/master/src/libslic3r/PresetBundle.cpp) reads JSON config bundles.

## LAN connection errors

Use the current **8-character LAN access code** from the printer's WLAN / LAN Only screen, with the printer IP and serial number. The app supplies MQTT username `bblp` and TLS port 8883 automatically, matching [BambuBar/Gantrybar's documented LAN setup](https://github.com/parametryczny/Gantrybar/blob/main/docs/connections-EN.md). The Cloud email verification code is a separate credential. A mode change may require updating the saved LAN code.

The printer normally presents a self-signed local certificate. Leave **Verify printer TLS certificate** off unless you have installed a trusted printer CA; LAN traffic still uses TLS. Cloud MQTT always verifies its certificate. Connection errors now distinguish certificate failure, unreachable network/port, invalid LAN-code length and MQTT login rejection. A subsequent disconnect preserves the original authentication error. Developer Mode determines control authorization after login; it does not repair a rejected MQTT password.

## Filament display

The app prefers firmware `remain_g` when provided. Otherwise it computes an estimate from `tray_weight × remain / 100`, displays `~` before the grams, and preserves unknown/empty values. Spool movement follows AMS target/current slot, stage and status: loading rotates forward, unloading backward, and active printing feeds slowly. Stale telemetry and reduced-motion preferences stop animation. An action request alone never starts the animation.

The commands and file format were checked against [Bambu Studio's filament parser](https://github.com/bambulab/BambuStudio/blob/master/src/slic3r/GUI/DeviceCore/DevFilaSystem.cpp), [Home Assistant's command definitions](https://github.com/greghesp/ha-bambulab/blob/main/custom_components/bambu_lab/pybambu/commands.py), and [OpenBambuAPI](https://github.com/Doridian/OpenBambuAPI/blob/main/mqtt.md). LAN firmware behavior can vary. Tests use simulated MQTT/FTPS boundaries; no physical heat, movement, filament change or print start was performed during this update.

## Filament re-read and advanced AMS settings

Open **Filament & AMS settings** from the dashboard or **AMS / Filament**. Re-read uses Bambu Studio's RFID operation for the selected AMS slot. Spool movement during identification/load/unload is firmware-managed; the app does not expose an invented standalone physical rewind/respool action. Generic filament without an RFID tag is configured through its material settings.

RFID identification requires an idle printer, an idle AMS and no filament detected at the toolhead. Unload first if requested. The toolhead sensor or preference values missing from a report are shown as unknown rather than inferred. Known AMS preferences follow the printer until edited; applying preferences uses the standard Studio request and preserves unspecified reported values on the backend.

**Auto-refill** controls the firmware option to switch to a matching available AMS spool at runout. It is separate from RFID startup/insertion and remaining estimation. It does not initiate a load/unload on its own when the preference is saved.

Source comparison: [Bambu Studio 02.08.02.61 DeviceManager.cpp](https://github.com/bambulab/BambuStudio/blob/v02.08.02.61/src/slic3r/GUI/DeviceManager.cpp). The AMS preferences request uses `calibrate_remain_flag` and all-unit scope, matching Studio.

## Print History and SD browser

**Print History** keeps observed completed jobs on this machine. The completion record is independent of whether its sliced file is still present. **Print again** opens the existing preparation screen with the recorded plate when available. If only an SD path is known, it imports that copy first. Review the file, plate, AMS mapping and bed clearance, then confirm Start as usual.

The app does not infer historical completions from files on the SD card. Older jobs are only shown if the workspace has a recorded completion. Local file links open the associated file and offer a download; an SD link opens the associated folder.

In **Files & Storage → Browse SD card**, navigate the folders exposed by the P1S local FTPS connection. Sliced 3MF and G-code files can be imported; unsliced projects can be opened in Studio. Files imported from outside the print cache must be sent before Start. Browsing never sends a print start, delete or format command. Firmware and local connection settings determine which folders are accessible. Bambu documents P1-series file browsing in its [Studio release notes](https://github.com/bambulab/BambuStudio/releases/tag/v01.08.00.57).

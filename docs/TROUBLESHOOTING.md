# Troubleshooting

| Symptom | What to check |
| --- | --- |
| Dashboard cannot reach server | Run `./run.sh`, leave its terminal open, and use the printed loopback URL. If port 8765 is busy, choose `PRINTWATCH_PORT=8766 ./run.sh`. |
| Model loading | The first process import and first inference can be slow. Subsequent calls are faster. Missing/checksum errors are repaired by rerunning `./setup.sh`; remove only the invalid model file if instructed by the checksum error. |
| Image has no boxes | Lower the Image lab threshold and compare with actual known failure photos. Check camera crop settings. No boxes does not prove a healthy print. |
| Video will not decode | Use a complete MP4 with H.264 video, under 200 MB and 10 minutes. Other containers depend on installed codec support; playlist files are not accepted as uploads. |
| Video review has no audio or fewer frames | Expected: the annotated review contains sampled frames and no audio. Increase sampling rate for shorter events; stream gaps/slow analysis can shorten playback. |
| Video export unavailable | Install FFmpeg or use an OpenCV build with H.264 encoding support. Frame preview and JSON may still be available; inspect the displayed warning. |
| Video test is already active | Stop the existing test, including a test in another app instance using the same data directory. Only one video test holds the video workspace lock at a time. |
| Model detects normal geometry | Improve lighting/angle, crop out background filament and reflections, raise thresholds, and leave auto-pause disarmed while tuning. |
| MQTT connection fails | Confirm printer IP, serial, LAN access code, same LAN, macOS Local Network permissions, and reachability of port 8883. Check guest-Wi-Fi isolation. The access code is not a Bambu account password. |
| Bambu Cloud sign-in fails | Choose the correct account region (Global for India); check your email/password, or try email-code sign-in. Provider rate limits and security challenges are shown as errors. Successful sign-ins are remembered encrypted; verification codes are not saved. |
| Authenticator sign-in blocked | The website verification endpoint may apply additional security checks. Try email-code sign-in or verify your account in Bambu Studio; the app does not bypass these checks. |
| No printers after Cloud sign-in | Check the account region and that the printer is bound to that account in Bambu Handy. Refresh the printer list. |
| Cloud controls connect, built-in camera does not | The P1S camera still needs a reachable local IP and LAN code. Use Find printer IP on the same network, or enter its IP from the printer screen. Cloud mode can stay enabled. Remote Cloud video is not bundled. |
| Cloud session disappears after restart | Use the updated server and sign in once to create the encrypted vault. Later restarts restore it automatically. Check the displayed credential-storage warning. Bambu can expire/revoke sessions and request verification again; sign-out deliberately disables automatic login. |
| MQTT status becomes stale while camera is live | Use the updated server: P1S sends delta reports without repeating unchanged state. The app merges those reports and requests a full state every 20 seconds. A missing explicit baseline for two minutes still blocks controls. Page navigation does not disconnect MQTT. |
| MQTT connected, no fresh job state | Verify the serial number and wait for `pushall`/print telemetry. A temperature-only update does not count as fresh job state. Reconnect after changing printer settings. |
| Pause delivered but not confirmed | MQTT delivery only means the broker accepted the packet. Protected P1 firmware (including the connected 01.10.00.00 printer) requires signed commands, including through Cloud MQTT. Check the MONITORING ONLY notice: use Handy/Studio for the print, or manually enable LAN Only + Developer Mode for direct app control. Access code and Cloud login alone cannot unlock it. No automatic retry is performed. |
| Built-in camera not opening | Check port 6000, LAN access code, and competing Bambu Studio/Handy camera viewers. This source is the P1S/P1P native JPEG stream, not X1 RTSP. Choose an external camera if needed. |
| USB camera unavailable on macOS | Allow Camera access for Codex/Terminal/Python under System Settings → Privacy & Security → Camera; capture retries automatically. Close competing apps; use index 0 for the built-in MacBook camera, or try 1/2 for an external webcam. Browser camera is an alternative with its own permission flow. |
| Browser webcam stops | Keep the tab open and the machine awake. Background-tab throttling may interrupt frames. Use Reconnect webcam; re-arm only after fresh analysis. Choose USB/server-side capture for longer sessions. |
| Network camera unavailable | Use the actual snapshot/stream endpoint. Check camera credentials, URL scheme, codec, network route, and whether the server machine can reach it. Camera URLs are never echoed in errors. |
| Auto-pause button unavailable | Require running monitoring, a fresh analyzed frame, fresh printer state, and an active RUNNING print. Start with a supervised print and manual control test. |
| Auto-pause disarmed unexpectedly | Review Activity. Outages, slow/stale frames, stopped monitoring, manual controls, and one completed/failed auto-pause attempt intentionally disarm it. It does not silently re-arm. |
| MPS errors | Switch inference device to CPU. The launch script enables PyTorch MPS fallbacks, but some library/version combinations can still fail. |
| Pi is slow | Start with 320 px input, longer intervals, and a lower-resolution camera feed; measure latency. Try the optional NCNN route. Keep the analyzed frame age below 10 seconds for automatic control. |
| Mac stops monitoring overnight | Keep `run.sh` running. Its idle-sleep prevention does not override lid closure, explicit sleep, logout, power loss, or terminal termination. |

The app supports local sliced-file import, FTPS SD transfer, explicit print start and typed P1S controls in compatible LAN mode; see [Printing](PRINTING.md). STL slicing, automatic unattended print initiation, firmware/network-mode changes and authorized Cloud command signing are outside its scope.

## Current print named in the report but preview missing

The job name arrives over MQTT; its embedded plate image must be read separately from SD storage over FTPS. The preview now tries the exact reported path and its `/cache` alternative. It reads small archives with ordinary `RETR`, avoiding FTP `REST` entirely. Larger archives can use ranges, with a temporary-file download fallback (512 MB / 180-second limit) if the printer rejects `REST` with 500/501/502/504. Temporary archives are removed after extracting the image; the private PNG cache remains.

On the connected P1S, the reported `MacBook_Air_Wall_Mount.gcode.3mf` was present at the SD root (835,387 bytes), and `REST` returned `502`. This was a transport compatibility bug, not a missing print report. Timeouts and refused file access now have distinct messages. The FTPS setup also selects binary mode before data-channel protection, consistent with the [open networking implementation’s FTPS notes](https://github.com/ClusterM/open-bamboo-networking/blob/master/research/06.03-ftps.md).

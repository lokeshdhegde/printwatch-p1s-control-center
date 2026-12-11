# RGB status lamp

Set up your controller in **Settings → RGB status lamp**. Saving a controller exposes lamp controls on the dashboard. Switch on **Follow printer** to display live printer states. Switching it off sends a blackout to the saved strip.

The dashboard has one brightness slider. **Day** uses that cap, **Night** applies the additional night cap, and **Auto** follows the Mac’s clock. Edit the night hours and cap under **Night schedule and strip options**.

## Scenes

| State | Default | Other combinations to try |
| --- | --- | --- |
| Printing | Green chase in the completed section, steady red track | Steady green fill, glowing progress edge, quarter marks |
| Heating / preparing | Orange flow | Orange glow or orange wave |
| Paused | Amber breathe | Constant amber or gradient |
| Detection or printer fault | Fast red blink | |
| Bed needs clearing | Fast red blink | |
| Power recovery | Fast red blink | |
| Finished | Green twinkle into steady green | Green breathe, repeating twinkle, solid green |
| Stopped / failed | Fast red blink | |
| Printer offline | Slow blue fade | Violet fade or off |
| Idle | Warm white | Ice blue, soft mint, pale lilac, warm white breathe |

Use **Scene colors and effects** in Settings to choose a preset or edit an effect. Fast red blink alternates pure red and black twice per second at 100% scene brightness, subject to the global and night caps.

Progress styles blend the last partly filled pixel so small changes show up on short strips. **Progress track strength** controls the remainder independently. The completion hold accepts 0–3600 seconds. A new job, outage, or fault takes priority. Strip direction applies to built-in effects. Native WLED effects use the controller’s direction and settings.

Progress effects ease into each reported position in about half a second. With the updated ESP sketch, the board glides the edge locally at up to about 60 updates per second while Printwatch sends only the target frame. WLED and older Printwatch ESP firmware receive intermediate positions at the configured FPS. Re-upload the updated sketch with your existing `secrets.h` to enable on-device glide.

The preview shows the effective output percentage after the cap. Choose **Day** or **Night cap** to compare brightness in the browser without changing the settings. Night dimming uses the Mac’s local 24-hour clock and also limits tests. The completion hold accepts 0–3600 seconds. A new job, outage, or fault takes priority. Strip direction applies to the built-in renderer. Native WLED effects use the WLED segment’s direction. Select 1–8 FPS for built-in hardware animations.

## WLED on ESP32 or ESP8266

1. Configure an addressable RGB strip in WLED. Create a dedicated regular **1D segment** for Printwatch. Use grouping 1, spacing 0, no mirror, no offset. Enter **the same LED count** (1–120) and the segment ID in Printwatch. Printwatch manages one target segment.
2. In **Settings → RGB status lamp**, choose WLED, enter the controller’s private IPv4 address and port, and save.
3. Turn the WLED controller on, then choose **Check connection**. This checks the saved controller and segment. Master power is controlled in WLED unless you enable the separate allowance. The brightness set on the WLED controller can further limit maximum output.
4. Enable **Follow printer** on the dashboard. Edit scenes and save them in Settings. For a WLED native scene, use the ID from the discovered list. The firmware determines which effects are available and how an effect uses its colors, palette, speed and intensity.

The integration writes only the selected segment and requests no UDP sync broadcast. Master power is opt-in. WLED keeps the last displayed scene if Printwatch stops. The printer-offline scene can still display when the printer goes offline while Printwatch is running. Use Printwatch ESP firmware for an app-offline pattern even when the Mac is down.

[WLED JSON API](https://kno.wled.ge/interfaces/json-api/) · [WLED wiring guide](https://kno.wled.ge/advanced/wiring-protips/)

## Printwatch ESP firmware with an offline watchdog

Open [the sketch](../firmware/status_lamp/status_lamp.ino) in Arduino IDE. Install your board’s ESP32 or ESP8266 Arduino core, ArduinoJson 7, and Adafruit NeoPixel. In that directory copy `secrets.h.example` to `secrets.h`. Set your Wi-Fi credentials, a random alphanumeric token of at least 16 characters, a suitable board GPIO, the LED count, and your strip’s color order. Use a properly powered addressable strip with the board and strip grounds connected.

Upload the sketch and use the device address printed on the 115200 serial monitor. In **Settings → RGB status lamp** choose **Printwatch ESP firmware**, enter the same token and LED count, save, then check the controller and enable **Follow printer** on the dashboard. The firmware receives only RGB frames and watchdog settings. After at least one valid frame, twelve seconds without frames triggers the saved **app-offline** effect locally while the ESP remains powered. Choose solid, double pulse, or off. Reconnecting returns it to the current scene.

Switching **Follow printer** off sends a blackout and pauses regular updates. Printwatch reports a connection error if the controller cannot confirm the blackout.

## Isolation

The dashboard stays on localhost. The lamp sends outbound HTTP only to a manually entered private IPv4 address and rejects redirects. Printer commands, monitoring, and their settings stay in the main app. Lamp configuration saves in `data/status-lamp-beta.json` with private file permissions. The firmware token is omitted from the browser API and sent only to its configured ESP on the local network. Use a trusted LAN and keep `secrets.h` local.

Lamp controls affect the configured RGB strip.

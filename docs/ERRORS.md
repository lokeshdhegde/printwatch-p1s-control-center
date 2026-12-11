# Errors & diagnostics

Open **Errors** in the sidebar or the top-right bell. Fault decoding, incident history and notifications run locally and do not need Gemini, an API key or cloud inference quota.

The initial English P1 catalog contains **470 print-error descriptions and 1,957 HMS descriptions**, version **202611052151**, fetched from Bambu's public endpoint on 8 November 2026. See `app/catalogs/SOURCE.json` for provenance. **Update code library** downloads a replacement only from that fixed public Bambu endpoint, validates it, and keeps the working offline catalog on failure. No printer serial, IP, access code, API key or account parameter is sent.

The implementation follows Bambu Studio's own sources:

- [HMS descriptions and link construction](https://github.com/bambulab/BambuStudio/blob/master/src/slic3r/GUI/HMS.cpp)
- [HMS attribute/code decoding](https://github.com/bambulab/BambuStudio/blob/master/src/slic3r/GUI/DeviceCore/DevHMS.cpp)
- [Severity levels](https://github.com/bambulab/BambuStudio/blob/master/src/slic3r/GUI/DeviceCore/DevHMS.h)
- [Public HMS host](https://github.com/bambulab/BambuStudio/blob/master/src/libslic3r/AppConfig.cpp)

The Wiki blocked automated page reads during implementation. This project therefore uses the official Studio catalog for messages, not invented explanations or scraped repair articles. Each decoded code links to Bambu's official resolver; HMS also has a Wiki article link. The serial-number parameter used by Studio is deliberately omitted. Some codes share a guide or have no published article yet; unknown codes remain explicitly unknown and retain the exact code with the official lookup link.

## What is collected

HMS combines both 32-bit fields: attribute then code, rendered as `HMS_AAAA-BBBB-CCCC-DDDD`. Looking up only the numeric `code` half loses the component identity. Print errors use a separate 8-digit table. HMS severity follows the official fatal/serious/common/info levels; known user-cancel and user-pause print statuses are informational and do not sound an alarm.

The printer callback captures error pushes even with live monitoring stopped. A background collector also tracks printer connection/control, camera, model and inference faults. Store error/warning/detection events and API mutation failures (including Gemini failures) become historical incidents. Error details are scrubbed with the same credential/private-path filtering as chat. No request body, authorization header or credential vault is copied into error history.

An unchanged fault is one incident, not a new alert for every status packet. Fresh explicit clear reports resolve it; stale/offline reports do not. HMS and print-error report availability are tracked separately, so a packet with no HMS baseline cannot falsely clear an old HMS incident. A later recurrence creates a new incident. Switching selected printers retains history without claiming another printer's faults are currently active. History and acknowledgment persist in the private local error database; recent resolved history is bounded.

## Alerts and controls

New non-informational incidents can display a popup, one sound per detected batch and an OS notification when permission is enabled. Critical faults are prioritized. Preferences and seen-notification IDs persist in the browser, and shared tabs receive storage updates to reduce repeated notifications. On initial page load, current unacknowledged faults can alert; old event history is not replayed.

Sound is enabled by default unless explicitly disabled, and shares the existing Settings sound preference. Browser audio still requires a real page interaction. **Test alerts** exercises the popup/sound without creating an incident or contacting/commanding the printer. Desktop notifications require the user's browser permission and the dashboard must remain open.

**Acknowledge** and **Acknowledge all** mark local notifications read. They never clear hardware errors, acknowledge the separate detection-policy latch, resume/cancel a job or send MQTT. **Ask Gemini** fills a troubleshooting prompt but does not send it automatically. Search can filter incident state/severity/source or look up any code/description in the offline catalog. Export downloads the locally stored incident report.

No synthetic fault was injected into the live printer for verification. Automated tests cover official code decoding, severity, unknown codes, deduplication, stale/partial reports, recurrence, persistence, redaction, API error capture and acknowledgment without printer commands.

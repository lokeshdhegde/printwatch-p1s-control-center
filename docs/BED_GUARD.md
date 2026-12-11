# Bed not cleared guard

Enable **Settings → Bed not cleared guard**. This is separate from spaghetti detection and is off until you opt in. It remembers that a completed/failed job may have left a part behind. It observes printer state independently of the inference loop, but compares camera frames only for a new print start. Automatic commands and camera checks require live monitoring to be running.

## Setup

1. Remove all parts, purge waste and tools. Put the bed in its normal starting view, keep the camera fixed and use stable lighting.
2. In the guard's region settings, include the **whole build surface**. The live preview outlines that region.
3. With the printer idle/finished and a fresh camera frame, check **I inspected the full bed** and capture the empty-bed reference. The reference stays private and local. No Gemini request, external model or training job is involved.
4. Leave **Manual resume** selected, or explicitly choose **Auto-resume after verified clear frames**. Default verification is five distinct fresh frames over eight seconds.

You can also manually confirm clearance without a reference. Manual confirmation is a short-lived pre-start clearance, not a new visual baseline. A reference cannot be captured while printing or paused. A changed printer/camera/region requires a separate reference; old references are never silently applied to a different view.

## Operation

After a completion/failed-to-idle transition, the bed is marked for the next start check. The guard stays idle: it does not fetch or compare camera frames while waiting, after completion or during normal printing. Settings uses an on-demand setup snapshot with a **Refresh setup view** button. Stale/missing/uncertain views cannot prove the bed empty. Capture is never automatically retrained on a finished part.

For prints launched through this app, a single fresh camera comparison runs before dispatch. An occupied or uncertain result blocks that start; explicit manual clearance is also accepted. A successful visual preflight expires after five seconds and is consumed by the job. For a job sent from Studio/Handy/another client, the guard checks once at the new-job transition in PREPARE/SLICING or a known early preparation stage. If clearance is missing, it makes **one pause attempt** while the printer still reports controllable pre-deposition preparation. It stops checking after that initial result. A failed or unconfirmed attempt is not automatically retried. Changes to late-arriving file/task metadata do not create another attempt. Enabling the feature in the middle of a normal print does not retrospectively identify the current model as an old part.

Layer 1 or positive print progress closes the window. Unknown/stale stages and printing stages cannot authorize a new camera check or a delayed bed-guard pause. In the official [P1S start G-code](https://github.com/bambulab/BambuStudio/blob/master/resources/profiles/BBL/machine/Bambu%20Lab%20P1S%200.4%20nozzle%20template%20machine_start_gcode.json), stage 13 can remain active through the nozzle load line. The guard therefore excludes stage 13; layer 0 / progress 0 alone does not prove that purge-line extrusion has not begun. A missed startup window is shown as inactive until the next new print.

The Errors center displays `PW_BED_NOT_CLEAR`, an application guard code rather than an invented Bambu HMS code. It uses the existing popup/sound/desktop-notification preferences. The guard does not change the failure detector's early-layer policy; it is a distinct pre-start obstruction check and can pause an early job even when failure-detection auto-pause is disarmed.

Remove the previous part, inspect the full bed and use **Bed clear — resume** or the normal Resume button. The confirmation explicitly records bed clearance before sending Resume. Gemini's resume card follows the same rule. **Confirm bed is clear** by itself sends no printer command. Resuming from the physical printer or another client is treated as a manual override; the guard does not repeatedly pause the same job or suppress normal failure protection afterward.

Automatic resume is restricted to this guard's own **confirmed** pause in the same job, repeated fresh clear comparisons captured after the pause, fresh printer status, permitted controls, healthy detection models and no hardware fault or latched detection alert. This opt-in paused verification is the only repeated camera comparison. Manual-resume mode performs no paused camera checks. It makes one resume attempt and then stops checking, including after an unconfirmed attempt. It never automatically resumes a user pause, an unrelated error pause, an unconfirmed pause or a pause restored after an application restart. Restart preserves the uncleared-bed and per-job-attempt bookmarks, but ownership is not restored for automatic resume.

## Camera comparison and limits

The local comparison uses ORB features with RANSAC to align a bed-plane view, then checks photometric change area and localized changed regions. Low texture, insufficient distributed inliers, a large pose/light change or inadequate overlap is **unknown**, not clear. See OpenCV's [feature/homography documentation](https://docs.opencv.org/4.13.0/d7/dff/tutorial_feature_homography.html).

This is a visual aid, not a certified physical interlock: small, hidden or low-contrast objects can be missed. A stopped/stale camera cannot perform visual checks. External jobs can begin homing or moving before the app receives a pausable state, so blocking their initial motion cannot be guaranteed. Manual resume is the recommended default; inspect the plate before sending a job.

All references/bookmarks are stored privately under `data/bed-guard/`, keyed by hashes of the selected printer/camera/region. No access code or API key is stored in them. Automated verification uses synthetic textured/obstructed images, mocked printer states and command dispatches; it does not test by obstructing or operating the live printer.

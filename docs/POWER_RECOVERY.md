# Power interruption recovery

**Settings → Power interruption recovery → Auto-resume after power interruption** saves immediately. It defaults to off and is independent of failure auto-pause and the bed-clear guard.

The app remembers a fresh RUNNING job. Restoration after an outage can take many minutes. A timer or network reconnect alone never authorizes recovery. Before a recovery request, the app requires:

- An observed running job and the active **0300-8007** power-loss prompt in the current MQTT connection. A manually paused job is ineligible.
- Fresh matching file identity, percentage, current/total layers, printer state and health. Exact filename normalization handles paths, standard print suffixes and encoding; conflicting specific names or nonzero task/job IDs block recovery. A generic plate filename alone is insufficient.
- PAUSE state within 3 percentage points and 5 layers of the saved checkpoint, with the same total layers. Missing/zeroed progress cannot replace a nonzero checkpoint.
- At least three distinct progress reports over 20 seconds after restoration. Settings allows 15–120 seconds and 3–10 reports.
- Permitted controls and no unrelated printer fault, failure-policy latch, bed-clear hold or competing action. Only the power-loss prompt is exempted from the recovery fault check.

**A cold nozzle, including 75 °C, zero heater targets or absent saved heater targets does not block firmware recovery.** Requiring heat before Resume was incorrect and has been removed.

The app uses Studio’s error-dialog recovery form: print.command=resume, the decimal error in err, param=reserve and the current job_id. If the P1S omits job_id in this connection, Studio’s empty-string default is used; task IDs are never substituted. An unchanged job ID received in this connection does not expire simply because later deltas omit it. The active prompt, connection, identity and guards are rechecked at dispatch. See [protocol research](BAMBU_STUDIO_RECOVERY.md).

Firmware owns reheating, recovery positioning and continuing its interrupted file. The app never guesses a filament temperature or injects heater, extrusion or motion G-code. Each attempt is persisted before publication.

## Retry only if still paused

Settings includes **Retry interval (seconds)** and **Maximum total Resume attempts**. Defaults are **180 seconds (3 minutes)** and **3 total attempts**, including the first request. The interval can be 60–1800 seconds and the total limit 1–5. The toggle and these settings stay saved across app restarts.

After sending Resume, the app waits for the configured interval. It then requests fresh printer status automatically; reloading the browser is unnecessary. Only fresh reports confirming that the same restored job is still PAUSE on the active **0300-8007** prompt, with the usual identity/progress/health/control checks clear, can authorize the next standard Resume request. Delivery uncertainty alone does not authorize it. An unresolved previous send must not overlap a retry, and commands must not accumulate while offline to fire later.

If the printer reports RUNNING, preparation, reheating or recovery in progress, the app keeps observing without another Resume. Once printing is verified, retries end. Manual Pause/Resume/Stop, a different job, a completed/cancelled job or an unrelated print error stops retrying; missing/stale status waits for a fresh connection/report instead of sending blindly. An active HMS fault holds recovery. If fresh HMS reports clear it while the same job still has the power-loss prompt, recovery may continue after all normal delay, refresh and stability checks. Clearing HMS never overrides a manual pause. The app never retries an unrelated/manual pause merely because a timer elapsed.

Attempt count and the next check time are saved before an attempt, so restarting the app neither resets the limit nor sends an immediate extra Resume. At the configured limit, recovery shows **LIMIT REACHED** and notifies you to inspect the printer and resume manually. Cancel recovery withdraws any remaining retries without a printer command.

## Verification after the request

RUNNING acknowledges a state transition; it does not prove that extrusion is ready. Recovery stays pending as REHEATING / VERIFYING PRINT until fresh nozzle/bed readings and targets are ready, the printer reports its printing stage, and its G-code position, layer or percentage advances. Reheating has no arbitrary short timeout that sends another Resume.

Between eligible Resume attempts, power recovery only observes and logs reports. It sends no recovery pause, heater, extrusion or motion command. Reheating and continuation stay under the printer firmware’s control. Other separately enabled features, such as failure-detection auto-pause and bed-clear protection, retain their own settings.

Missing MQTT PUBACK does not prove non-delivery. Fresh expected-state reports can still confirm print-control state without republishing. With neither acknowledgement nor an expected state, the command remains uncertain. Later heat/stage/progress reports can verify recovery without a second request. A later retry is considered only after the saved delay and a fresh status check showing the same power-loss pause remains eligible.

## Status and history

Settings/dashboard show the job, readings, saved heater targets for reference, phase, blockers, attempts used/allowed and the next retry-check countdown. REHEATING and VERIFYING PRINT mean the app is observing firmware recovery, not preparing another Resume. REFRESHING means status is being refreshed before retry eligibility is decided. Logs retain reported temperatures, targets and field ages at triggers, attempt reasons/counts, request outcomes and recovery verification. Recovery/action logs also retain numeric HMS/print-error codes with connection session, health-field ages and revisions; error incidents retain their report session and field revision. Credentials and raw MQTT are excluded. Earlier entries lacking this evidence cannot establish which wire report caused a fault.

MQTT reconnect clears the previous connection’s merged report, not just its timestamps. Retained broker status cannot authorize recovery or create a current health incident. Until fresh HMS arrives, an older unresolved incident remains unresolved; missing health is not treated as an all-clear.

### 29 November 2026 diagnosis

The event log showed a first Resume attempt at 14:15:36 IST without MQTT acknowledgement or a confirmed state change. Its delayed retry stalled on “Waiting for a fresh recovery job ID”; manual app requests at 14:24:43 and 14:24:57 failed at the same check before publication. A subsequent interruption also stalled there before any attempt. A transient toolhead HMS (`0500-0300-0001-0002`) then permanently latched recovery off even after its incident cleared.

Regression tests reproduced cached job/HMS data surviving automatic MQTT reconnect, the unnecessary job-ID age requirement, and the permanent HMS latch. These are corrected. The historical logs do not establish whether the printer originally reported a real startup communication fault or whether a cached report contributed to a particular toolhead incident. The new provenance records distinguish those cases going forward; active firmware faults are never silently ignored.

Cancel recovery sends no printer command. Manual Pause/Resume/Stop withdraws automation. Explicit dashboard/chat Resume also selects the error-specific payload when the active power-loss prompt is present; ordinary pauses keep normal Resume.

The part must remain adhered to the plate. During recovery the bed-clear guard does not mistake boot reports for a finished part or a new job. Private bookmarks/attempt markers contain no credentials, expire after 24 hours and survive app restarts. Firmware permissions and physical adhesion remain outside the app’s control.

Tests use synthetic telemetry and mocked publication: cold boot, long restoration/reheating, exact Studio payloads, absent/stale IDs, changed prompts, other faults, missing progress, delayed retries, observation without extra actions, stale/preparation reports, uncertain delivery, attempt-limit persistence and duplicate prevention. They do not cause a physical outage, heating, resume or pause.

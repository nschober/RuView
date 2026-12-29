# Classic ESP32 colocated-pair adapter (preliminary)

**Status:** RuView-fork live lab panel and raw capture path implemented; movement validation is not complete. This is not RuView firmware support for the original ESP32.

**Current status (2026-12-29, amended 00:34 EST):** the one-ESP Pi-access-point stream is live on `wlan1`; the RuView Sensing tab reports fresh CSI at 40 frames/s. The enabled adapter service listens on the familiar port 8765 and root opens the Sensing tab directly. First-run onboarding is skipped on this direct sensor view. The base RuView pose API remains offline. The app reports a ready 120-frame baseline after a calibration request was logged at 00:32:44; whether the scene was empty is not known, so do not use it as validated empty calibration. No controlled motion performance has been demonstrated.

## Scope and hardware facts

The initial NousFlux hardware is two classic ESP32-D0WD-V3 boards. Their antennas are mounted next to each other. They therefore form one short transmitter-to-receiver link. They are not two spatially separated views of a room, and this arrangement cannot by itself provide a defensible 2-D location or “above / same level / below” result.

The receiver firmware in the NousFlux repository emits one JSON record per accepted CSI packet using `lltf20-bins2-25-v1`. Each record contains 48 amplitude values, channel, RSSI, noise estimate, sequence, and receiver timestamp. The stream does not include complex I/Q values. Consequently it does not carry phase; a conversion that sets Q to zero would invent a phase measurement and is prohibited in this adapter.

RuView's ADR-018 parser expects signed I/Q pairs. Its current ESP32 CSI node firmware targets ESP32-S3 and ESP32-C6; it does not target the original ESP32. This adapter preserves the observed amplitude records and uses RuView's host-side architecture and open-source processing as a reference. It does not claim binary ADR-018 compatibility or run RuView's complex-I/Q path.

## Data path

```mermaid
flowchart LR
  A[Classic ESP32 sender] -->|controlled Wi-Fi probe| B[Colocated classic ESP32 receiver]
  B -->|USB serial JSON: 48 amplitude bins + RSSI + metadata| C[Pi / host adapter]
  C --> D[Append-only raw JSONL capture]
  C --> E[Amplitude-only time-series features]
  E --> F[quality gate]
  F --> G[motion-change score]
  G --> H[RuView-style event/UI integration]
  F -->|weak link, stale, malformed| I[insufficient signal]
```

**Drawing NF-RV-001, Rev A, 2026-12-28.** Preliminary system data-flow drawing; not an electrical or placement drawing. The actual board orientation and spacing must be documented from a photograph/measurement before build guidance is issued.

```mermaid
flowchart LR
  U[Existing Wi-Fi uplink on Pi wlan0] --- P[Pi host]
  P -->|64-byte UDP probe, nominal 40 Hz| A[USB Wi-Fi AP adapter / wlan1, 2.4 GHz ch 6]
  A -. over-air Wi-Fi .-> R[One classic ESP32 receiver, CSI enabled]
  R -->|USB serial JSON: 48 amplitude bins + RSSI| P
  P --> C[Raw capture + quality gate + experimental motion score]
  C --> D[Dashboard: motion or insufficient signal]
```

**Drawing NF-RV-002, Rev A, 2026-12-28.** Preliminary one-ESP data-path drawing for NF-RV-HW-004. It is not an electrical schematic or coverage drawing. Do not connect or bridge the two Wi-Fi interfaces; the existing uplink stays on `wlan0`, while the AP runs on the separate adapter. USB adapter model and its exact port must be confirmed after reconnection.

## Conservative analysis contract

1. Keep every valid input JSON line as a raw capture record with host receive time and source port.
2. Derive per-record features from the measured amplitude vector only: mean, median, robust spread, normalized binwise change against a calibrated baseline, packet freshness, sequence continuity, RSSI, and noise-floor margin.
3. Calibrate robust per-bin center and dispersion during an operator-declared quiet interval. Freeze or strongly slow the baseline during candidate motion so sustained activity cannot immediately become “empty.”
4. Report motion-related link change only after the signal-quality gate passes. Missing or stale packets produce `INSUFFICIENT_SIGNAL`, not `NO_MOTION`.
5. Keep the manual direction labels as training/annotation data. One colocated link does not encode a guaranteed direction. No automatic directional arrow is emitted until held-out, repeated trials show direction classification above a predeclared baseline.
6. Show CSI mean/change and confidence provenance beside each event. Confidence is calibrated from held-out data, not equated to an arbitrary motion score.

## First decisive experiment: NF-RV-E001

**Hypothesis:** with the two colocated boards fixed in place, a human crossing the radio's available multipath field creates repeatable short-time changes in the 48-bin amplitude vector that exceed both the empty-scene distribution and non-motion controls, while packet-quality checks remain valid.

**Controls:** (A) empty room; (B) person stationary at the same marked location; (C) walking through the marked path; (D) ordinary Wi-Fi traffic without a person crossing; (E) receiver/sender restart; (F) HVAC/fan if present. Do not change antenna placement during E001.

**Capture protocol:** use the same firmware, channel, sender rate, USB ports, and colocated geometry for all trials. Record raw JSONL continuously with trial labels in a separate manifest. Split by whole trial into exploratory and held-out sets before threshold tuning. Repeat each condition at least five times in randomized order. Preserve dropped/invalid record counts.

**Primary outcomes:** valid packet rate, quality-unavailable fraction, movement detection rate, false alarms per hour in empty and non-motion controls, event delay, and the distribution of per-bin normalized change. Compare the candidate against an RSSI-only threshold baseline on exactly the same held-out recordings.

**Predeclared screening gate (engineering target, not a performance claim):** at least 4/5 walking trials trigger within 2 seconds; no more than 1/5 empty trials trigger; and traffic/restart controls are marked unavailable or do not trigger more than 1/5. If not, the current mechanism is rejected or narrowed before adding complexity. E001 is not complete until physical recordings are taken.

## Known limits and next steps

- Colocated antenna elements are highly correlated; spatial diversity is not established.
- A detectable link change does not identify a person, room, floor, direction, or distance.
- Human movement may create little change if the direct path dominates or the geometry is in a fade-insensitive region.
- Interference, furniture changes, doors, temperature, and device gain drift can change amplitudes. Control trials and a separate quality score are necessary.
- The radio and ESP32 boards are physically unverified for this fork during this documentation pass.

Original next step (superseded by the dated log entries below): power the registered sender (`4c:c3:82:28:3a:40`) while leaving the receiver (`4c:c3:82:15:79:5c`) connected, confirm both device metadata records and fresh CSI frames, then run E001. A RuView deployment using its native firmware requires supported S3/C6 nodes; buying those is not required to test this amplitude-only adapter.

## Tool usage

From this repository root:

```sh
python3 -m pip install pyserial
python3 tools/classic_esp32_amplitude_capture.py \
  --port /dev/ttyUSB1 --baud 115200 --label walking-trial-01 \
  --output captures/esp32-amplitude.jsonl
```

Replay a previously saved raw JSON-lines stream (one original firmware JSON object per line):

```sh
python3 tools/classic_esp32_amplitude_capture.py \
  --replay captures/raw.jsonl --label empty-heldout \
  --output captures/empty-heldout-scored.jsonl
```

The output is append-only JSONL. `raw` contains the validated original frame; `analysis` contains calibration/quality/motion fields. The default score threshold and warmup are exploratory parameters, not validated settings. Use the identical recordings for baseline and candidate comparisons and split whole trials before tuning. Do not infer room direction or location from the score.

## RuView-fork live application

Run the adapter host from the repository root; it now serves RuView's own UI
and adds the classic ESP32 receiver to its existing Sensing tab:

```sh
python3 tools/classic_esp32_dashboard.py \
  --serial /dev/ttyUSB1 --bind 0.0.0.0 --http-port 8765 \
  --record captures/ruview-classic-live.jsonl
```

Open `http://<Pi-address>:8765/` to see the data in RuView's existing
Sensing tab. The UI is served from the repository's normal `ui/index.html`;
the tab reads the adapter from the local sidecar's `/api/state`. The old
compact diagnostic panel remains at `/classic-esp32`. The adapter card shows
link quality, the measured temporal amplitude-change trace, frame rate, radio
metadata, frame count, and the calibration control. This integration does not
feed amplitude-only classic ESP32 data into RuView's pose classifier. Use
`--bind 127.0.0.1` to keep the unauthenticated research UI off the LAN.

Press **CALIBRATE EMPTY** while the monitored scene is still. The prototype collects 120 measured frames (about three seconds at the observed rate) and sets a robust per-bin median/MAD baseline. Each frame counts bins whose absolute residual exceeds 3.5 robust scales; five or more marks a raw candidate, and three of the most recent five frames are required for the displayed candidate. The displayed 0–100 index is normalized breadth of changed bins; it is not a calibrated probability. The baseline is held during candidates and only moves slowly on non-candidate frames. A stale or low-rate stream is marked unavailable/degraded separately from motion.

The panel uses the RuView fork as its source repository and visual integration point, but deliberately does not call the main ADR-018 complex-I/Q, pose, or vitals path. A Python host sidecar was chosen for this first runnable prototype because the local Pi had no Cargo toolchain and the RuView workspace checkout was missing initialized submodules; the first `cargo check` stopped at the missing `vendor/rufield/crates/rufield-adapters/Cargo.toml`. The sidecar uses `pyserial` and the exact live JSON schema; it is not a claim that RuView's standard ESP32 firmware supports D0WD-V3.

## Attribution

RuView is the upstream project at https://github.com/ruvnet/ruview. The local base was cloned at commit `b7742c9e9a97eb34e34b38d21d6080c76a996e49`. Preserve the upstream license notices and repository attribution. This document describes a local research adaptation; it does not imply endorsement by RuView maintainers.

## Engineering log

### NF-RV-SW-001 — adapter parser and scoring smoke check

- **Date:** 2026-12-28, local workstation time (exact clock time not recorded).
- **State:** completed software smoke check; no physical sensing test was performed.
- **Objective/hypothesis:** verify the new host tool accepts the documented 48-bin JSON schema, rejects malformed records, completes the warmup state, and flags a deliberately changed vector in its amplitude-only scoring path.
- **Hardware/wiring/placement:** none used for this check. The known planned pair is two colocated classic ESP32-D0WD-V3 boards; that hardware configuration was not attached to the tool during this software check.
- **Software:** local RuView side branch `codex/classic-esp32-colocated-pair`; `tools/classic_esp32_amplitude_capture.py`; synthetic in-memory test vector only.
- **Procedure:** ran `python3 -m py_compile tools/classic_esp32_amplitude_capture.py`, then imported the module and passed one valid schema record, one malformed JSON line, 20 constant calibration records, and one test record in which 12/48 bins were changed.
- **Criteria set before run:** compile/import succeeds; valid frame retained; malformed JSON rejected; scorer exits calibration after 20 frames; a changed-bin test returns `motion_candidate=true`.
- **Observed result:** all checks passed. The test score was 100.0 with 12 changed bins. This is only a deterministic software-path check, not evidence that human movement produces such a vector.
- **Damage:** none. **Data:** no raw physical recordings created.
- **Interpretation/limits:** parser and code path execute as intended for this fixture. No serial port, actual firmware output, empty-room noise, packet-loss control, human movement, or baseline comparison was exercised. The score is a normalized heuristic, not probability or localization.
- **Next action:** run against an actual saved CSI JSONL capture, then execute NF-RV-E001 using randomized empty/still/walking/network-traffic trials with held-out evaluation.

### NF-RV-SW-002 — align input validation and avoid opening reset pulse

- **Date:** 2026-12-28; exact local time not recorded.
- **State:** completed software review and smoke check; no serial device opened.
- **Objective:** match `parse_frame` validation to the actual NousFlux receiver's `decode_receiver` schema and avoid toggling ESP32 auto-reset lines while opening the serial port.
- **Changes:** require 12-character lowercase receiver/AP MAC strings, channel 1–14, nonnegative integer sequence/timestamp, bounded integer RSSI/noise, 48 finite amplitude values in 0–256, and at least one nonzero bin. Reject JSON booleans where integer/numeric values are expected. Configure DTR/RTS low before opening and request an exclusive serial port, matching the existing NousFlux receiver opener.
- **Exact verification:** `python3 -m py_compile tools/classic_esp32_amplitude_capture.py`; then a Python import-level check validated one valid frame, rejected invalid channel/MAC/boolean sequence/boolean amplitude/out-of-range amplitude/all-zero vector, calibrated on 20 constant records, and detected an 8-bin changed test vector; `git diff --check` passed.
- **Results/limits:** all software checks passed. No physical UART was opened; no human movement result was produced. Exclusive serial opening is Linux/POSIX-oriented and is the immediate target here.
- **Next:** attempt capture only after the existing service releases the receiver UART; confirm that the visible port is the CSI receiver by observing its JSON stream.

### NF-RV-HW-001 — live receiver stream check; no CSI packets

- **Date/time:** 2026-12-28 14:49 UTC (from host timestamp in the capture).
- **State:** attempted physical serial check; receiver firmware identity confirmed; no movement or CSI trial completed.
- **Objective/hypothesis:** determine whether the single visible UART was emitting CSI JSON that the adapter can capture.
- **Hardware:** `/dev/ttyUSB0`, enumerated USB-UART board; serial metadata identified receiver MAC `4cc38215795c`, channel 6. No second ttyUSB/ttyACM device was present at test time. The radio sender's power state is unknown.
- **Firmware:** stream identified itself as `nousflux-csi-v1`, role `receiver`; exact firmware binary hash was not re-read during this check.
- **Procedure/command:** stopped `verdant-radar-web.service`, ran `timeout 8s python3 tools/classic_esp32_amplitude_capture.py --port /dev/ttyUSB0 --baud 115200 --label live-idle-smoke --output /tmp/ruview-classic-csi-smoke.jsonl`, then restarted the service. Service reported active after restart.
- **Predetermined criterion:** observe at least one valid 48-bin CSI JSON line during the 8-second receiver check.
- **Observed:** 35 serial lines were captured, including ESP-IDF boot text and `META,protocol=nousflux-csi-v1,role=receiver,channel=6,mac=4cc38215795c`. Valid CSI frames: 0. No motion was attempted. The first observed boot line includes `POWERON_RESET`; the cause and whether the serial open contributed are undetermined.
- **Artifact:** [`captures/NF-RV-HW-001-receiver-no-csi.jsonl`](../captures/NF-RV-HW-001-receiver-no-csi.jsonl).
- **Interpretation:** the connected device is the receiver expected by the firmware. The single-link sensor cannot run until it receives probe packets from the matching sender MAC. This is a missing radio input, not a parser or display result. One brief capture cannot prove sender absence if it was powered independently or was out of range.
- **Damage:** none observed. Dashboard service was restored and is active.
- **Next action:** power the registered sender board. The running dashboard now displays a receiver-specific “waiting for its probe sender” explanation. Confirm the sender META record and CSI count advance before any movement test.

### NF-RV-SW-003 — serial timeout handling and receiver metadata

- **Date:** 2026-12-28; software change after NF-RV-HW-001.
- **State:** implemented; syntax and diff checks run. Physical retest pending sender power.
- **Finding:** the first CLI version treated pyserial's empty read after a one-second timeout as EOF, so it returned before later CSI could arrive. The live attempt also showed receiver startup metadata but the CLI classified it as generic unparsed text.
- **Change:** serial reader now remains open through empty timeouts, periodically prints a waiting state, writes raw unparsed serial lines to its output for diagnosis, and recognizes the NousFlux receiver/sender META record without counting it as CSI.
- **Verification:** Python compile; parser/metadata and changed-vector in-memory smoke checks; `git diff --check`. No movement or CSI frame was available to validate the physical scoring behavior.
- **Next:** after the sender is powered, capture until the receiver reports valid CSI, then compare movement against empty and traffic controls.

### NF-RV-SW-004 — active dashboard identifies the missing probe sender

- **Date:** 2026-12-28; software change after NF-RV-HW-001.
- **State:** implemented in the active Verdant Cyberdeck dashboard working tree and verified over its local `/api/state`; source is in `/home/kali/verdant-cyberdeck/cyberdeck/recon_csi.py` and `tests/test_recon_health.py`.
- **Objective:** make the live UI distinguish an attached CSI receiver waiting for its peer from a generic “waiting for frames” or no-motion state.
- **Change:** parse the receiver/sender `META` startup lines, expose role/MAC/channel in diagnostics, and show “CSI receiver firmware online; waiting for its probe sender to transmit” when only the receiver is present.
- **Verification:** `python3 -m pytest -q tests/test_recon_health.py` returned 7 passed. Restarted `verdant-radar-web.service`; it is active. A GET to `http://127.0.0.1:8765/api/state` returned receiver role `4cc38215795c`, channel 6, `frames: 0`, and the explicit wait reason.
- **Limit:** this is device/stream health, not detection. The dashboard still has no CSI movement input until the sender transmits.
- **Next:** power/attach the sender, then confirm its META record and CSI arrival in the dashboard before attempting a movement trial.

### NF-RV-HW-002 — end-to-end amplitude stream capture

- **Date/time:** 2026-12-28 14:59 UTC to approximately 15:00 UTC.
- **State:** completed live data-path smoke test; exploratory and uncontrolled; no movement result.
- **Objective/hypothesis:** with both existing ESP32 boards powered, determine whether the side-fork host can parse and retain receiver CSI frames.
- **Setup:** receiver `4cc38215795c` on `/dev/ttyUSB0`, sender `4cc382283a40` on `/dev/ttyUSB1`, both reporting protocol `nousflux-csi-v1`, fixed channel 6. The existing radar service was stopped during the exclusive port read and restored afterward; `systemctl is-active` returned `active`.
- **Exact command:** `timeout 8s python3 tools/classic_esp32_amplitude_capture.py --port /dev/ttyUSB0 --baud 115200 --label exploratory-uncontrolled-live --output captures/NF-RV-HW-002-live-csi-smoke.jsonl`.
- **Criteria:** pass the data-path check if the host accepts consecutive 48-bin frames with progressing receiver records; this is not a motion criterion.
- **Measured result:** 285 valid frames in the capture, about 40 frames/s. RSSI range -4 to -3 dBm, median -3 dBm; noise floor -96 dBm. Mean of the 48 reported amplitude values ranged 55.27–69.42 raw units (median 63.10). Adjacent-frame mean absolute amplitude difference median 7.51 raw units, 95th percentile 11.94. All 285 vectors differed. These are link measurements; the scene was not controlled or labeled.
- **Artifacts:** raw enriched capture `captures/NF-RV-HW-002-live-csi-smoke.jsonl`; reproducible plot source `tools/plot_amplitude_capture.py`; measured plots `captures/NF-RV-HW-002-live-csi-smoke.png` and `.svg`.
- **Distribution note:** raw JSONL recordings include the boards' MAC addresses. They remain on the lab Pi and are ignored by Git; the public fork contains the derived plots, method, and code, not those raw device identifiers.
- **Unexpected observation:** receiver RSSI was extremely high at -3 dBm while the boards are colocated. This is measured, not proof of ADC clipping. The application flags a strong-link placement concern; a separation/orientation test is needed to determine whether multipath sensitivity improves.
- **Interpretation:** host ingestion works at a useful frame rate. Distinct vectors alone do not show human movement. No empty-room, walking, interference, or held-out comparison occurred.
- **Next:** deploy/launch the RuView-fork panel and make a labeled empty calibration, then run walking and controls at fixed placement. Separately increase board spacing as a controlled factor after baseline trials.

### NF-RV-SW-005 — dedicated RuView-fork panel implementation

- **Date:** 2026-12-28; exact local time not recorded.
- **State:** implemented in source, software-smoke checked; live panel launch still pending.
- **Design decision:** keep the measurement in a distinct amplitude-only path with a dedicated lab page and raw recording. Do not place values into `CsiFrame` I/Q or label them as ADR-018, phase, room position, or pose.
- **Files:** `tools/classic_esp32_dashboard.py`, `tools/classic_esp32_amplitude_capture.py`, `ui/classic-esp32.html`, `tools/plot_amplitude_capture.py`.
- **Software checks:** Python bytecode compile, 120-frame synthetic quiet baseline completion, one changed-vector scoring path, metadata parsing, and `git diff --check` passed. These are code checks, not physical classifier validation.
- **Toolchain limitation:** Kali's `cargo` and `rustc` were absent. After installing them, `cargo check -p wifi-densepose-sensing-server --bin ruview-classic-esp32` could not load the RuView workspace because `vendor/rufield` submodule content was not initialized. The local filesystem had 293 MB free, so initializing the large workspace dependencies was not attempted. The abandoned Rust-binary draft was removed; a standalone Python sidecar was selected for the runnable prototype. RuView's original server code and licensing files were not changed.
- **Next:** run the panel against the current hardware, calibrate only when the area is intentionally empty, and collect controlled physical trials. If the panel is adopted, package startup and host-specific install paths as a later milestone.

### NF-RV-HW-003 — live RuView-fork panel with the two attached nodes

- **Date/time:** 2026-12-28, 10:24–10:27 EST.
- **State:** completed live data-path and rendering check; not a movement-detection experiment.
- **Objective/hypothesis:** verify that the fork's separate amplitude-only panel can read the attached receiver stream, expose current signal quality and frame rate, and render the requested 1200×400 three-level control/terminal layout.
- **Hardware and wiring:** receiver `4c:c3:82:15:79:5c` on `/dev/ttyUSB0`; sender `4c:c3:82:28:3a:40` on `/dev/ttyUSB1`; classic ESP32-D0WD-V3 boards remain mounted next to one another; fixed channel 6. Receiver USB serial is owned by the RuView-fork sidecar. No antenna, placement, or wiring change was made.
- **Firmware/software:** existing NousFlux `nousflux-csi-v1` amplitude stream; fork branch `codex/classic-esp32-colocated-pair`; Python host sidecar `tools/classic_esp32_dashboard.py` and UI `ui/classic-esp32.html`.
- **Procedure/commands:** `python3 -m py_compile tools/classic_esp32_dashboard.py tools/classic_esp32_amplitude_capture.py tools/plot_amplitude_capture.py`; launch `python3 tools/classic_esp32_dashboard.py --serial /dev/ttyUSB0 --bind 0.0.0.0 --http-port 8766 --record captures/ruview-classic-live.jsonl --record-max-mb 64`; query `curl -fsS http://127.0.0.1:8766/api/state`; render with `firefox --headless --window-size 1200,400 --screenshot /tmp/ruview-classic-1200x400-rev3.png http://127.0.0.1:8766/`.
- **Predetermined data-path pass:** API reports both peer MACs and fresh frames at >=20 frames/s; HTML contains three level boards and three terminal panes; the rendered screenshot is 1200×400. Passing this does not count as movement validation.
- **Observed result:** API returned receiver `4c:c3:82:15:79:5c`, sender `4c:c3:82:28:3a:40`, channel 6, 40.0 frames/s, calibration `not_calibrated`, receive RSSI -3 dBm, and quality `degraded` with reason `very high receive level; test greater node separation`. Screenshot visually shows the trace, one separate live strip, three level/button columns, and three bottom terminals at 1200×400.
- **Changes during this entry:** added a true application uptime field rather than labeling frame count as uptime; removed the repeated strong-link warning that clipped the sensor terminal; saved the screenshot as `captures/NF-RV-SW-006-live-panel-1200x400.png`.
- **Control and limitations:** no human movement, empty-room, stationary-person, network-traffic, fan/HVAC, door, or disconnect control was run. No calibration was started because the room state was not declared empty. High RSSI is a measured concern, not proof of clipping. The receiver/sender are colocated and do not provide spatial direction.
- **Unexpected behavior:** at initial startup the UI screenshot showed “NO SIGNAL” before the receiver worker delivered frames; a later screenshot after the stream settled showed live values. This is expected startup timing, not a missing-data result.
- **Next action:** user should move the nodes to the intended test spacing/orientation, then with the monitored area empty press one **CALIBRATE EMPTY** button. After baseline reaches `READY`, run the controlled empty/stationary/walking/traffic/restart trials in NF-RV-E001. Do not press direction buttons until a person is actually moving in the named level/direction; those presses are labels, not detector controls.

### NF-RV-SW-006 — compact terminal status and screenshot verification

- **Date/time:** 2026-12-28, 10:24–10:27 EST.
- **State:** implemented and visually inspected in a real headless Firefox capture; no physical sensing performance claim.
- **Hypothesis:** at the requested 1200×400 viewport, explicit application uptime and nonduplicated quality text will fit the terminal row without changing the three level columns or live-data bar.
- **Change:** add `app_uptime_seconds` to `/api/state`; render uptime separately from CSI frame count; remove the duplicate “strong link” line because the quality reason already contains that warning.
- **Evidence:** `captures/NF-RV-SW-006-live-panel-1200x400.png`; live API check returned 40 frames/s and `not_calibrated`; Python compile succeeded; `git diff --check` succeeded.
- **Interpretation:** requested layout and live status fit the 1200×400 screenshot. Firefox startup capture can precede serial data arrival, so final visual evidence was taken after the API had accumulated fresh frames. Detector thresholds and direction classifier remain unvalidated.
- **Next:** preserve this view and collect first labeled physical trials only after an explicit quiet calibration and a spacing check.

### NF-RV-SW-007 — publish the RuView-based side fork

- **Date/time:** 2026-12-28, 10:28 EST.
- **State:** completed; source branch pushed to the user's GitHub fork.
- **Repository ancestry:** fork `https://github.com/nschober/RuView`, parent `https://github.com/ruvnet/ruview`; this checkout retains `origin` as upstream and uses `fork` for the user's repository.
- **Branch/commit:** `codex/classic-esp32-colocated-pair`, initial panel commit `2ac894d` (`Add classic ESP32 amplitude lab panel`). The branch includes the earlier amplitude adapter/diagnostic commits and this live panel, UI, plots, and logbook update.
- **Exact command:** `git push -u fork codex/classic-esp32-colocated-pair`.
- **Observed result:** GitHub created the branch at `https://github.com/nschober/RuView/tree/codex/classic-esp32-colocated-pair`. The first push attempt used the upstream `origin` and was rejected with HTTP 403; no upstream change was made. The fork remote was then added and the push succeeded.
- **Data handling:** active/raw JSONL captures and manual direction labels remain local because they include device identifiers and are large; `.gitignore` records these paths. The derived, non-identifying plot and 1200×400 UI screenshot are included.
- **Next:** make the empty-baseline and controlled physical movement recordings locally, then update this branch with test results only after measurements exist.

### NF-RV-HW-004 — Pi AP to one ESP32 CSI smoke test

- **Date/time:** 2026-12-28, approximately 11:58–12:12 EST.
- **State:** completed packet/CSI path smoke test; one-ESP movement performance remains unverified. The strict one-ESP control was not met because the second ESP sender was still powered and transmitting during this capture, although the receiver filtered for the Pi AP BSSID.
- **Objective/hypothesis:** determine whether the Pi can act as the Wi-Fi transmitter while a single classic ESP32 receives the AP's packets and reports CSI, removing the second ESP from the active sensing link.
- **Hardware and wiring:** receiver ESP32-D0WD-V3 `4c:c3:82:15:79:5c` on `/dev/ttyUSB0`; Pi `wlan0` remained associated to the existing 5 GHz network; a separate AP-capable USB adapter was used as `wlan1`, configured as 2.4 GHz channel 6 AP `NousFluxProbe`. The unrelated second ESP (`4c:c3:82:28:3a:40`) remained connected during the smoke capture. No board-level wiring or antenna modification was made.
- **Firmware/software:** ESP-IDF 5.4.2 station-mode receiver, CSI enabled, AP-BSSID filtering and reconnect handling; host sender `tools/pi_wifi_probe_sender.py` generated 64-byte UDP probes at 40 Hz; host panel/capture ran from `tools/classic_esp32_dashboard.py` and `tools/classic_esp32_amplitude_capture.py`. Final firmware source was compiled in the NousFlux tree; its copied source hash was `b933c4b899c0a34ec6ada4a894e4866ebbd677a44b3a9cabffce1295ac635246`. This is not a separate build in the RuView checkout.
- **Procedure:** configure only `wlan1` as an AP while leaving `wlan0` untouched; associate the ESP station; send periodic UDP probes; filter CSI by the BSSID actually joined; capture raw JSON records. Exact launch commands are in `firmware/classic-esp32-pi-csi/README.md`. The temporary firmware secret is stored only in a local mode-0600 sdkconfig file and is not in this repository.
- **Predetermined interpretation:** valid CSI packets from the Pi AP prove receive/parse transport only. A sensing pass would additionally require predeclared, repeated empty-vs-controlled-motion separation on held-out trials; that criterion was not evaluated in this smoke test.
- **Observed:** one capture contained 3,316 valid, unique amplitude vectors over 138.60 seconds, with an interruption/max gap of 53.43 seconds and 49 sequence gaps. Packet rate while active was 39–40 Hz; whole-capture average was 23.92 Hz. RSSI range was -41 to -23 dBm (median -25 dBm); noise median was -92 dBm. Across 48 amplitude bins, per-frame mean ranged 18.21–44.71 (median 33.60). The panel later reported `Pi probe AP is not connected; retrying`, `quality=unavailable`, and no current frames after the USB adapter disappeared. Kernel/network state confirmed `wlan0` still up and no `wlan1`; the cause of the adapter's disappearance was not established.
- **Files:** raw recording `captures/NF-RV-HW-004-pi-ap-smoke.jsonl` remains local and is ignored by Git; derived plot `captures/NF-RV-HW-004-pi-ap-smoke.png` and `.svg`; firmware source `firmware/classic-esp32-pi-csi/`; pre-flash full receiver flash backup `/home/kali/experiment-backups/NF-RV-HW-003-nodeb-pre-pi-ap-4MB.bin`, SHA-256 `21e228f2f51aafdea5ef87d838cb92f0f1660998f673b6118be66576a489b3d6`.
- **Conclusion/limits:** yes, one ESP can receive CSI from a Pi-generated Wi-Fi AP probe when the Pi has a second AP-capable radio and the ESP firmware joins that AP. The experiment verifies this data path only. It does not demonstrate that motion changes are detectable, distinguish upstairs from same-floor movement, or establish coverage. The nearby second ESP is a confound for claiming a strict one-transmitter environment. Current live stream is unavailable because the USB AP adapter disappeared.
- **Next decisive action:** reconnect one AP-capable USB Wi-Fi adapter; verify it enumerates as the secondary WLAN interface without disturbing `wlan0`; run with the second ESP disconnected; record a quiet control, repeatable walking trials, idle network traffic, and adapter-loss/recovery. Keep trial groups separated for threshold tuning and held-out evaluation. Do not enable automatic location labels based on this capture.

### NF-RV-SW-008 — one-ESP Pi AP mode and fault reporting

- **Date/time:** 2026-12-28.
- **State:** implemented; firmware compiled with ESP-IDF 5.4.2 and flashed to the receiver; host code syntax and diffs checked. Hardware validation is partial as described in NF-RV-HW-004.
- **Change:** added station-mode AP association, AP-BSSID CSI filtering, joined-IP metadata, reconnect handling, a Pi UDP probe sender, parser support for `waiting_for_ap` / `mode=pi-ap`, and UI status that distinguishes unavailable sensing from no-motion. Added a safe firmware copy and build instructions to the RuView side fork.
- **Checks:** exact source compiled successfully in `/home/kali/nousflux/firmware-src`; copied firmware source hash matches. `git diff --check` passed before this log entry. A physically observed Pi AP stream reached 39–40 frames/s during the smoke test. No motion classifier performance test was run.
- **Current fault:** USB Wi-Fi adapter absent; sender and dashboard processes remain alive, retrying/waiting. API reports `quality=unavailable`, not `no movement`.
- **Next:** restore adapter, perform strict one-ESP controlled comparison, then evaluate fixed vs adaptive probes only if baseline data show a reproducible motion effect.

### NF-RV-HW-005 — USB adapter re-enumeration and one-ESP stream recovery

- **Date/time:** 2026-12-28, approximately 15:45–15:47 EST.
- **State:** completed live link recovery and short stream stability check; no motion test.
- **Objective/hypothesis:** after the AP adapter reappeared, verify USB hub enumeration, AP state, ESP association, and sustained CSI without reflashing.
- **Hardware/topology:** USB tree shows Pi USB2 root → VIA Labs hub → Raspberry Pi USB3 hub → downstream VIA VL813 hub. Two CP2102 bridges are present as `/dev/ttyUSB0` and `/dev/ttyUSB1`; an M5Stack Launcher SD storage device is also attached. Under the sibling downstream hub, the AP adapter enumerated as Realtek `0bda:0811` / RTL8812AU with `rtl88XXau`, creating `wlan1`. Other attached radio hardware also enumerated: TP-Link `2357:011e` / RTL8811AU (`wlan3`), MediaTek `0e8d:7610` (`wlan2`), and RTL2838 DVB-T receiver. They were not used for this test. Existing `wlan0` remained associated to `BooksandBakes` on 5 GHz.
- **Setup:** NetworkManager profile `nf-pi-probe` active on `wlan1`, SSID `NousFluxProbe`, AP mode, channel 6, `10.42.0.1/24`. Receiver remained on `/dev/ttyUSB0`; no reflashing or wiring change. Restarted `tools/classic_esp32_dashboard.py` on port 8766 and `tools/pi_wifi_probe_sender.py --interface wlan1 --rate 40`.
- **Control/criteria:** verify expected ESP MAC is the only AP client and CSI freshness remains >=20 Hz over a short idle interval. This is a data-path criterion only; movement needs a separate controlled comparison.
- **Observed:** `ip neigh` showed only `10.42.0.156` with ESP MAC `4c:c3:82:15:79:5c`. API showed mode `pi-ap`, channel 6, RSSI -14 dBm, quality `good`, and 40.0 Hz. At one snapshot there were 2,059 frames and 116 parse errors. No threshold crossing was reported. The `parse_errors` field includes non-CSI serial lines and is not a packet-loss count. The default scorer reached its 120-frame startup baseline automatically; the area was not declared empty, so this baseline is provisional and not valid empty calibration.
- **Artifacts:** active recording `/tmp/NF-RV-HW-005-one-esp-reconnect.jsonl`; preserved local snapshot `/home/kali/experiment-backups/NF-RV-HW-005-one-esp-reconnect.jsonl`, 1,657,325 bytes, SHA-256 `49e66b6e64cac7fd61922b63cd6f2ab8645887439e9e33573f37d997aa6cc542`. Raw records contain device identifiers and remain uncommitted. Dashboard and sender processes were left running.
- **Conclusion/limits:** USB adapter and hub path are currently functional, and a single ESP receiver is again streaming CSI from the Pi AP at a stable observed rate. This shows neither human-motion sensitivity nor floor/direction selectivity. Repeated disconnects of an RTL2838 DVB-T device appeared in recent kernel events; they are separate from the AP adapter in the current USB tree and their cause was not investigated.
- **Next:** when the monitored area is explicitly empty, clear/restart baseline then use the UI's **CALIBRATE EMPTY** control; only after it reaches ready, collect labeled quiet and walking trials. Keep the other ESP disconnected for the strict one-ESP comparison.

### NF-RV-SW-009 — integrate classic CSI into the RuView Sensing tab

- **Date/time:** 2026-12-28.
- **State:** implemented; static routes/API and visual check completed. This is now the Pi's direct Sensing URL when the sidecar is running.
- **Change:** the adapter sidecar serves RuView's actual `ui/index.html` and static assets at `/`. RuView's existing Sensing tab contains the classic ESP32 feed as a native panel, with live quality, temporal link-change trace, RSSI/channel, frame rate, frame count, and empty-baseline control. Its native header status now distinguishes `CSI live · pose API offline`. Three columns of manual above/device/below labels are available in a collapsed section, with accepted/rejected color feedback. The old compact page remains at `/classic-esp32`.
- **Evidence:** root page title is `WiFi DensePose: Human Tracking Through Walls`; static module route served the new SensingTab; API returned live Pi-AP state. The initial test selected the wrong serial node after USB re-enumeration. `esptool.py chip_id` verified `/dev/ttyUSB1` as receiver `4c:c3:82:15:79:5c`; selecting it restored 40 Hz CSI. Headless Firefox at 1200×395 CSS pixels showed the full adapter card within the viewport (`card bottom=370.5`), 24 manual label buttons, `CSI LIVE`, and 40.0 Hz. Screenshot: `/tmp/ruview-native-sensing-1200x400-final.png` (local only; not committed).
- **Safety of interpretation:** the UI calls the trace temporal link change and does not draw a room blip. It labels the classic amplitude feed as separate from RuView pose inference. The Sensing tab continues polling even if Three.js is unavailable; the standard 3D surface is optional and not required for the classic adapter card.
- **Checks:** Python bytecode compile, JavaScript syntax checks, existing `source-labels.test.mjs`, and `git diff --check` passed. No empty calibration was started and no movement test was run.
- **Next:** when the user declares the area empty, press the integrated calibration control, then collect separate quiet and walking trials. Do not turn manual labels into automatic location claims without held-out evidence.

### NF-RV-SW-010 — persistent Pi startup for RuView adapter

- **Date/time:** 2026-12-28, approximately 23:55 EST.
- **State:** installed, enabled, and physically streaming under systemd.
- **Change:** added `deploy/systemd/ruview-classic-csi.service` and `deploy/systemd/ruview-pi-probe.service`. The adapter service uses the receiver's verified `/dev/serial/by-path/...usb-0:1.1.2.3:1.0-port0` instead of assuming a ttyUSB number, serves RuView's native Sensing UI at port 8766, and records locally with a 64 MiB cap. The sender service waits/retries on the Pi's `wlan1` interface at 40 Hz.
- **Validation:** `systemd-analyze verify` reported no unit errors; `systemctl enable --now` succeeded for both; both showed `active (running)`; API returned good CSI, 40 Hz, receiver MAC `4cc38215795c`, and IP `10.42.0.156`. RuView UI rendered in Firefox at 1200×395 with the card bottom at y=370.5 and header text `CSI live · pose API offline`. A manual label click before calibration was correctly rejected and briefly colored red; no label was written.
- **Limit:** the base RuView pose API is not running. This service starts the native RuView frontend and the classic CSI adapter; it does not start Rust pose inference. The currently observed 40 Hz transport is not a motion-detection result.
- **Next:** verify after a Pi reboot and USB hub re-enumeration; then do an explicitly empty calibration and collect physical held-out movement/control data.

### NF-RV-SW-011 — correct the live URL and remove the blocking first-run tour

- **Date/time:** 2026-12-29, approximately 00:28–00:30 EST.
- **State:** completed and verified on the Pi.
- **Observed failure:** both adapter services were active and CSI was live, but the previous legacy URL `:8765` had no listener; the RuView adapter was on `:8766`. The RuView first-run onboarding modal could cover the Sensing card. Logs also showed 404s for core pose endpoints because the sidecar is not the RuView Rust pose API.
- **Change:** move the adapter UI service to familiar port 8765, add a conflict with the old `verdant-radar-web.service` that owns the shared receiver/port, redirect `/` to `/#sensing`, and skip the auto-start tour on this direct sensor view. The header still distinguishes `CSI live · pose API offline`.
- **Completed verification:** disabled the old `verdant-radar-web.service` without deleting its unit, installed the updated RuView adapter unit on port 8765, and restarted both adapter units. `GET /` returns RuView's `index.html` with an in-page default to `#sensing` (HTTP 200; no HTTP redirect loop). Headless Firefox at 1200×395 opened `http://127.0.0.1:8765/`, ended at `/#sensing`, found no onboarding overlay, showed `CSI LIVE`, `CSI live · pose API offline`, 40.0 Hz, and fit the card through y=370.5. `/api/state` reported good Pi-AP CSI at 40 Hz. The old 8766 port is intentionally no longer served.
- **Correction to calibration interpretation:** a `POST /api/calibrate` appeared in the service log at 00:32:44, after the restart. The API now reports a ready 120-frame baseline, but no operator statement confirms the scene was empty. Treat it as an unverified baseline, not a validated empty calibration.
- **Next:** user must confirm the area is empty before clearing/recalibrating, then participate in the controlled movement comparison. The pose API remains offline; do not expect RuView pose inference from this sidecar.

### NF-RV-SW-012 — provide the missing RuView sensing WebSocket

- **Date/time:** 2026-12-29, approximately 00:45–00:50 EST.
- **State:** implemented and verified.
- **Failure:** RuView's Sensing service requested `/ws/sensing` from the adapter
  port and received 404, so the header said the pose backend was offline even
  while `/api/state` showed live CSI.
- **Change:** added a WebSocket upgrade handler on the same HTTP port. It sends
  RuView-shaped JSON frames from the measured CSI snapshot every 500 ms,
  including `source=esp32-classic-csi`, `source_state=live_unverified`, RSSI,
  temporal-change-derived features, node health, and the conservative
  `active/absent` classification. It is a transport bridge; it does not invent
  phase, pose, or location.
- **Verification:** Python `websockets` client completed a real handshake to
  `ws://127.0.0.1:8765/ws/sensing` and received live frames with source,
  `live_unverified`, and measured RSSI. The HTTP API remained at 40 Hz. The
  Sensing frontend can now connect to its expected endpoint.
- **Limit:** this is not RuView's Rust pose WebSocket. The classic ESP32 stream
  remains amplitude-only and one-link; the bridge exposes measured link
  features, not pose inference.

# Classic ESP32 colocated-pair adapter (preliminary)

**Status:** preliminary host-side capture/scoring tool implemented; physical movement validation is not complete. This is not RuView firmware support for the original ESP32.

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

Next: power the registered sender (`4c:c3:82:28:3a:40`) while leaving the receiver (`4c:c3:82:15:79:5c`) connected, confirm both device metadata records and fresh CSI frames, then run E001. A RuView deployment using its native firmware requires supported S3/C6 nodes; buying those is not required to test this amplitude-only adapter.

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

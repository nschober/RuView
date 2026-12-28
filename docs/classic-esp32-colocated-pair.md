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

Next: smoke-test the UART adapter and offline replay path against actual saved CSI, then run E001 with the user present. A RuView deployment using its native firmware requires supported S3/C6 nodes; buying those is not required to test this amplitude-only adapter.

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

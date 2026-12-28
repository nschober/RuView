#!/usr/bin/env python3
"""Capture/analyze NousFlux classic-ESP32 amplitude-only CSI JSON.

This deliberately does not encode amplitudes as ADR-018 I/Q. It preserves raw
frames and emits an experimental amplitude-only score with a quality state.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import ipaddress
import math
import pathlib
import re
import sys
import time
from typing import TextIO

LAYOUT = "lltf20-bins2-25-v1"
N_BINS = 48
ADDRESS = re.compile(r"^[0-9a-f]{12}$")


def parse_frame(line: str) -> dict | None:
    try:
        obj = json.loads(line)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(obj, dict) or obj.get("v") != 1 or obj.get("type") != "csi":
        return None
    if obj.get("layout") != LAYOUT:
        return None
    if (not all(isinstance(obj.get(key), str) and ADDRESS.fullmatch(obj[key])
                for key in ("rx", "ap"))):
        return None
    if type(obj.get("ch")) is not int or not 1 <= obj["ch"] <= 14:
        return None
    if (type(obj.get("seq")) is not int or obj["seq"] < 0
            or type(obj.get("us")) is not int or obj["us"] < 0):
        return None
    if type(obj.get("rssi")) is not int or not -127 <= obj["rssi"] <= 0:
        return None
    if type(obj.get("noise")) is not int or not -127 <= obj["noise"] <= 0:
        return None
    if not isinstance(obj.get("amp"), list) or len(obj["amp"]) != N_BINS:
        return None
    if not all(type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 256
               for v in obj["amp"]) or not any(obj["amp"]):
        return None
    return obj


def parse_meta(line: str) -> dict | None:
    if not line.startswith("META,"):
        return None
    fields = dict(part.split("=", 1) for part in line.strip().split(",")[1:] if "=" in part)
    if (fields.get("protocol") != "nousflux-csi-v1"
            or fields.get("role") not in {"sender", "receiver"}):
        return None
    if fields.get("status") == "waiting_for_ap":
        return {"protocol": fields["protocol"], "role": fields["role"],
                "mode": fields.get("mode", ""), "status": "waiting_for_ap"}
    if not ADDRESS.fullmatch(fields.get("mac", "")):
        return None
    try:
        channel = int(fields["channel"])
    except (KeyError, ValueError):
        return None
    if not 1 <= channel <= 14:
        return None
    peer = fields.get("peer", "")
    if peer and not ADDRESS.fullmatch(peer):
        return None
    address = fields.get("ip")
    try:
        if address:
            address = str(ipaddress.IPv4Address(address))
    except ipaddress.AddressValueError:
        return None
    return {"protocol": fields["protocol"], "role": fields["role"],
            "mode": fields.get("mode", "esp-now"), "channel": channel,
            "mac": fields["mac"], "peer": peer or None, "ip": address}


def median(values: list[float]) -> float:
    return float(sorted(values)[len(values) // 2]) if values else 0.0


class AmplitudeOnlyScorer:
    """Warm-up robust baseline, then freeze its update during candidate motion."""

    def __init__(self, warmup: int = 80, threshold: float = 3.5,
                 min_changed_bins: int = 5, auto_calibrate: bool = True):
        self.warmup = warmup
        self.threshold = threshold
        self.min_changed_bins = min_changed_bins
        self.auto_calibrate = auto_calibrate
        self.calibrating = auto_calibrate
        self.history: collections.deque[list[float]] = collections.deque(maxlen=warmup)
        self.center: list[float] | None = None
        self.scale: list[float] | None = None
        self.last_rx = 0.0
        self.last_seq: int | None = None

    def start_calibration(self) -> None:
        self.history.clear()
        self.center = None
        self.scale = None
        self.last_rx = 0.0
        self.last_seq = None
        self.calibrating = True

    def clear_calibration(self) -> None:
        self.history.clear()
        self.center = None
        self.scale = None
        self.last_rx = 0.0
        self.last_seq = None
        self.calibrating = False

    def process(self, frame: dict, now: float) -> dict:
        gap = now - self.last_rx if self.last_rx else None
        sequence_gap = (frame["seq"] - self.last_seq) & 0xFFFFFFFF if self.last_seq is not None else None
        self.last_rx, self.last_seq = now, frame["seq"]
        snr = frame["rssi"] - frame["noise"]
        if snr <= 0 or (gap is not None and gap > 2.0):
            return {"quality": "insufficient", "reason": "nonpositive SNR or stale stream",
                    "motion_score": None, "changed_bins": 0, "snr_db": snr,
                    "sequence_gap": sequence_gap}

        amps = [float(v) for v in frame["amp"]]
        if self.center is None:
            if not self.calibrating:
                return {"quality": "uncalibrated", "motion_score": None,
                        "changed_bins": None, "snr_db": snr,
                        "sequence_gap": sequence_gap,
                        "reason": "operator has not started empty calibration"}
            self.history.append(amps)
            if len(self.history) < self.warmup:
                return {"quality": "calibrating", "calibration_frames": len(self.history),
                        "calibration_required": self.warmup, "motion_score": None,
                        "changed_bins": 0, "snr_db": snr, "sequence_gap": sequence_gap}
            columns = [[row[i] for row in self.history] for i in range(N_BINS)]
            self.center = [median(col) for col in columns]
            self.scale = [max(2.0, median([abs(v - self.center[i]) for v in col]) * 1.4826)
                          for i, col in enumerate(columns)]
            self.calibrating = False
            return {"quality": "ready", "calibration_frames": self.warmup,
                    "motion_score": 0.0, "changed_bins": 0, "snr_db": snr,
                    "sequence_gap": sequence_gap}

        assert self.scale is not None
        z = [abs(v - c) / s for v, c, s in zip(amps, self.center, self.scale)]
        changed = sum(v >= self.threshold for v in z)
        # Score is a normalized breadth-of-change measure, not a probability.
        score = 100.0 * min(1.0, changed / max(self.min_changed_bins * 2, 1))
        motion = changed >= self.min_changed_bins
        if not motion:
            # Slow center adaptation only in non-candidate frames. Scale remains
            # fixed for this run so an event cannot instantly raise its own bar.
            alpha = 0.002
            self.center = [c + alpha * (v - c) for v, c in zip(amps, self.center)]
        return {"quality": "ready", "motion_candidate": motion,
                "motion_score": round(score, 1), "changed_bins": changed,
                "max_normalized_change": round(max(z), 2), "snr_db": snr,
                "sequence_gap": sequence_gap,
                "score_semantics": "heuristic normalized breadth; not probability or location"}


def iter_lines(source: TextIO):
    for line in source:
        if line.strip():
            yield line


def iter_serial_lines(stream):
    """Yield lines or None on timeout; an empty pyserial read is not EOF."""
    while True:
        data = stream.readline()
        yield data.decode("utf-8", errors="replace") if data else None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--port", help="USB serial device, e.g. /dev/ttyUSB1")
    src.add_argument("--replay", type=pathlib.Path, help="Replay saved JSONL capture")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--output", type=pathlib.Path, required=True,
                    help="Append enriched records here; raw input is preserved in each record")
    ap.add_argument("--label", default="unlabeled", help="Trial condition annotation")
    ap.add_argument("--warmup", type=int, default=80)
    ap.add_argument("--threshold", type=float, default=3.5)
    ap.add_argument("--min-changed-bins", type=int, default=5)
    args = ap.parse_args()
    if args.warmup < 20 or args.min_changed_bins < 1:
        ap.error("warmup must be >=20 and min-changed-bins >=1")

    if args.port:
        try:
            import serial  # type: ignore
        except ImportError:
            print("Install pyserial in the chosen Python environment: python -m pip install pyserial", file=sys.stderr)
            return 2
        # Match NousFlux's receiver opener: lower modem-control lines before
        # open, because some ESP32 USB-UART bridges reset the chip on DTR/RTS.
        stream = serial.Serial(port=None, baudrate=args.baud, timeout=1,
                               dsrdtr=False, rtscts=False, exclusive=True)
        stream.dtr = stream.rts = False
        stream.port = args.port
        stream.open()
        stream.reset_input_buffer()
        source = iter_serial_lines(stream)
    else:
        stream = args.replay.open("r", encoding="utf-8")
        source = iter_lines(stream)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    scorer = AmplitudeOnlyScorer(args.warmup, args.threshold, args.min_changed_bins)
    accepted = rejected = 0
    last_idle_note = time.monotonic()
    try:
        with args.output.open("a", encoding="utf-8", buffering=1) as out:
            for line in source:
                if line is None:
                    if time.monotonic() - last_idle_note >= 2:
                        print(f"waiting for valid CSI JSON · accepted={accepted} unparsed={rejected}", flush=True)
                        last_idle_note = time.monotonic()
                    continue
                host_ns = time.time_ns()
                frame = parse_frame(line)
                if frame is None:
                    meta = parse_meta(line)
                    if meta is not None:
                        record = {"record_type": "nousflux-device-meta-v1",
                                  "host_time_utc": dt.datetime.fromtimestamp(host_ns / 1e9, dt.timezone.utc).isoformat(),
                                  "host_time_ns": host_ns, "trial_label": args.label,
                                  "meta": meta}
                        out.write(json.dumps(record, separators=(",", ":")) + "\n")
                        print(f"device online: role={meta['role']} mac={meta['mac']} channel={meta['channel']}; "
                              "receiver will wait for CSI probe packets", flush=True)
                        continue
                    rejected += 1
                    # Keep a short sample of wrong firmware/schema output. It
                    # makes an empty CSI capture diagnosable without guessing.
                    record = {"record_type": "serial-line-unparsed-v1",
                              "host_time_utc": dt.datetime.fromtimestamp(host_ns / 1e9, dt.timezone.utc).isoformat(),
                              "host_time_ns": host_ns, "trial_label": args.label,
                              "raw_text": line.rstrip("\r\n")[:2048]}
                    out.write(json.dumps(record, separators=(",", ":")) + "\n")
                    if rejected <= 3 or rejected % 50 == 0:
                        print(f"unparsed serial line {rejected}: {record['raw_text'][:160]!r}", flush=True)
                    if args.port and time.monotonic() - last_idle_note >= 2:
                        print(f"waiting for valid CSI JSON · accepted={accepted} unparsed={rejected}", flush=True)
                        last_idle_note = time.monotonic()
                    continue
                accepted += 1
                record = {"record_type": "classic-esp32-amplitude-only-v1",
                          "host_time_utc": dt.datetime.fromtimestamp(host_ns / 1e9, dt.timezone.utc).isoformat(),
                          "host_time_ns": host_ns, "trial_label": args.label,
                          "raw": frame, "analysis": scorer.process(frame, time.monotonic())}
                out.write(json.dumps(record, separators=(",", ":")) + "\n")
                a = record["analysis"]
                print(f"{record['host_time_utc']} {a['quality']} "
                      f"score={a.get('motion_score','—')} changed_bins={a.get('changed_bins',0)} "
                      f"rssi={frame['rssi']}dBm snr={a.get('snr_db','—')}dB accepted={accepted} rejected={rejected}", flush=True)
    except KeyboardInterrupt:
        print("capture stopped by operator", file=sys.stderr)
    finally:
        stream.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

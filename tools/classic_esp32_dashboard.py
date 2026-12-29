#!/usr/bin/env python3
"""RuView fork dashboard for the classic ESP32 amplitude-only CSI experiment."""
from __future__ import annotations

import argparse
import base64
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import hashlib
import mimetypes
import os
from pathlib import Path
import sys
import threading
import time
import struct
from urllib.parse import unquote, urlsplit

try:
    from .classic_esp32_amplitude_capture import AmplitudeOnlyScorer, parse_frame, parse_meta
except ImportError:  # direct script launch from this tools directory
    from classic_esp32_amplitude_capture import AmplitudeOnlyScorer, parse_frame, parse_meta

REPO_ROOT = Path(__file__).resolve().parents[1]
UI_ROOT = REPO_ROOT / "ui"
UI = UI_ROOT / "classic-esp32.html"
REQUIRED_BASELINE = 120


def sensing_ws_frame(state: "LiveState") -> dict:
    snap = state.snapshot()
    score = snap.get("motion_score")
    rssi = snap.get("rssi_dbm")
    changed = snap.get("changed_bins") or 0
    variance = (float(snap.get("adjacent_change") or 0.0) / 48.0)
    motion = min(1.0, float(score or 0.0) / 100.0)
    quality = snap.get("quality")
    return {
        "source": "esp32-classic-csi",
        "source_state": "live_unverified" if quality in {"good", "degraded"} else "unavailable",
        "timestamp": time.time(),
        "features": {
            "mean_rssi": rssi if rssi is not None else -100,
            "variance": variance,
            "motion_band_power": motion,
            "breathing_band_power": 0.0,
            "spectral_power": float(changed),
            "dominant_freq_hz": 0.0,
            "change_points": 1 if snap.get("motion_candidate") else 0,
        },
        "classification": {
            "motion_level": "active" if snap.get("motion_candidate") else "absent",
            "confidence": motion if score is not None else 0.0,
        },
        "nodes": [{"node_id": 0, "rssi_dbm": rssi, "stale": quality == "unavailable"}],
        "node_features": [{
            "node_id": 0, "rssi_dbm": rssi if rssi is not None else -100,
            "stale": quality == "unavailable", "features": {"variance": variance},
            "classification": {"motion_level": "active" if snap.get("motion_candidate") else "absent",
                               "confidence": motion if score is not None else 0.0},
        }],
    }


def websocket_send_json(sock, payload: dict) -> None:
    data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    header = bytearray([0x81])
    if len(data) < 126:
        header.append(len(data))
    elif len(data) < 65536:
        header.append(126); header.extend(struct.pack("!H", len(data)))
    else:
        header.append(127); header.extend(struct.pack("!Q", len(data)))
    sock.sendall(bytes(header) + data)


def serve_sensing_websocket(handler, state: "LiveState") -> None:
    key = handler.headers.get("Sec-WebSocket-Key")
    if not key or handler.headers.get("Upgrade", "").lower() != "websocket":
        handler.send_error(400, "WebSocket upgrade required")
        return
    accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
    handler.send_response(101, "Switching Protocols")
    handler.send_header("Upgrade", "websocket")
    handler.send_header("Connection", "Upgrade")
    handler.send_header("Sec-WebSocket-Accept", accept)
    handler.end_headers()
    handler.request.settimeout(1.0)
    try:
        while True:
            websocket_send_json(handler.request, sensing_ws_frame(state))
            try:
                incoming = handler.request.recv(2)
                if incoming and incoming[0] & 0x0F == 0x8:
                    break
            except TimeoutError:
                pass
            time.sleep(0.5)
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass


class LiveState:
    def __init__(self, recording: Path, record_max_mb: int = 64):
        self.started_at = time.monotonic()
        self.lock = threading.RLock()
        self.scorer = AmplitudeOnlyScorer(warmup=REQUIRED_BASELINE, auto_calibrate=False)
        self.times = deque(maxlen=160)
        self.history = deque(maxlen=360)
        self.candidates = deque(maxlen=5)
        self.vectors = deque(maxlen=20)
        self.annotations = deque(maxlen=80)
        self.meta = None
        self.latest = None
        self.frames_total = 0
        self.parse_errors = 0
        self.status = "waiting for receiver metadata and CSI"
        self.quality = "unavailable"
        self.quality_reason = "no valid CSI frames received"
        self.calibration = "not_calibrated"
        self.last_at = None
        self.recording = recording
        self.annotation_path = recording.with_name("direction-labels.jsonl")
        self.record_max_bytes = max(1, record_max_mb) * 1024 * 1024
        recording.parent.mkdir(parents=True, exist_ok=True)
        self.file = recording.open("a", encoding="utf-8", buffering=1)
        self.record_bytes = recording.stat().st_size
        self.recording_full = self.record_bytes >= self.record_max_bytes

    def close(self):
        with self.lock:
            self.file.close()

    def start_calibration(self):
        with self.lock:
            self.scorer.start_calibration()
            self.candidates.clear()
            self.calibration = "collecting"
            self.status = "collecting quiet baseline; keep the monitored area still"

    def clear_calibration(self):
        with self.lock:
            self.scorer.clear_calibration()
            self.calibration = "not_calibrated"
            self.candidates.clear()
            self.status = "baseline cleared; calibrate an empty interval"

    def ingest_line(self, line: bytes):
        text = line.decode("utf-8", errors="replace").strip()
        if not text:
            return
        meta = parse_meta(text)
        if meta:
            with self.lock:
                self.meta = meta
                if meta.get("status") == "waiting_for_ap":
                    self.status = "Pi probe AP is not connected; retrying"
                    self.quality, self.quality_reason = "unavailable", "receiver is not associated with the Pi probe AP"
                elif not self.frames_total:
                    self.status = f"receiver online on channel {meta['channel']}; waiting for CSI probe packets"
            return
        frame = parse_frame(text)
        if frame is None:
            with self.lock:
                self.parse_errors += 1
            return

        now = time.monotonic()
        host_ns = time.time_ns()
        with self.lock:
            analysis = self.scorer.process(frame, now)
            if self.scorer.center is not None:
                self.calibration = "ready"
            self.times.append(now)
            while self.times and now - self.times[0] > 1.0:
                self.times.popleft()
            mean = sum(frame["amp"]) / len(frame["amp"])
            self.vectors.append(frame["amp"])
            previous = self.latest["raw"]["amp"] if self.latest else None
            adjacent = (sum(abs(a-b) for a,b in zip(frame["amp"], previous)) / 48
                        if previous else 0.0)
            raw_candidate = bool(analysis.get("motion_candidate"))
            self.candidates.append(raw_candidate)
            candidate = len(self.candidates) == 5 and sum(self.candidates) >= 3
            self.frames_total += 1
            record = {"record_type": "classic-esp32-amplitude-only-v1",
                      "host_time_utc": datetime.fromtimestamp(host_ns / 1e9, timezone.utc).isoformat(),
                      "host_time_ns": host_ns, "raw": frame, "analysis": analysis}
            encoded = json.dumps(record, separators=(",", ":")) + "\n"
            if not self.recording_full and self.record_bytes + len(encoded.encode("utf-8")) <= self.record_max_bytes:
                self.file.write(encoded)
                self.record_bytes += len(encoded.encode("utf-8"))
            else:
                self.recording_full = True
            self.last_at = now
            self.latest = {"raw": frame, "analysis": analysis}
            self.history.append({"t_ms": host_ns // 1_000_000, "mean_amplitude": mean,
                                 "adjacent_change": adjacent,
                                 "score": analysis.get("motion_score"),
                                 "candidate": candidate})
            rate = len(self.times)
            if rate < 20:
                self.quality, self.quality_reason = "degraded", "fewer than 20 CSI frames in the last second"
            elif frame["rssi"] >= -5:
                self.quality, self.quality_reason = "degraded", "very high receive level; test greater node separation"
            else:
                self.quality, self.quality_reason = "good", "fresh CSI stream"
            self.status = ("movement-related link change candidate" if candidate else
                           "monitoring; no threshold crossing" if self.calibration == "ready" else
                           f"collecting quiet baseline ({analysis.get('calibration_frames', 0)}/{REQUIRED_BASELINE})" if self.calibration == "collecting" else
                           "CSI live; calibrate an empty interval")

    def snapshot(self):
        with self.lock:
            age_ms = None if self.last_at is None else int((time.monotonic() - self.last_at) * 1000)
            quality, reason = self.quality, self.quality_reason
            candidate = bool(self.history[-1]["candidate"]) if self.history else False
            if age_ms is None or age_ms > 1000:
                quality, reason, candidate = "unavailable", "CSI stream stale or unavailable", False
            latest = self.latest or {}
            frame = latest.get("raw", {})
            analysis = latest.get("analysis", {})
            calibration_frames = len(self.scorer.history) if self.calibration == "collecting" else REQUIRED_BASELINE if self.calibration == "ready" else 0
            return {"app": "RuView Classic ESP32 Amplitude Lab",
                    "source": "classic-esp32-amplitude-json-v1",
                    "status": self.status, "quality": quality, "quality_reason": reason,
                    "app_uptime_seconds": max(0, int(time.monotonic() - self.started_at)),
                    "rx": frame.get("rx") or (self.meta or {}).get("mac"),
                    "ap": frame.get("ap"), "channel": frame.get("ch") or (self.meta or {}).get("channel"),
                    "mode": (self.meta or {}).get("mode", "unknown"),
                    "receiver_ip": (self.meta or {}).get("ip"),
                    "peer_bssid": (self.meta or {}).get("peer"),
                    "rssi_dbm": frame.get("rssi"), "noise_dbm": frame.get("noise"),
                    "sequence": frame.get("seq"), "frames_total": self.frames_total,
                    "parse_errors": self.parse_errors, "rate_hz": float(len(self.times)),
                    "age_ms": age_ms,
                    "mean_amplitude": (sum(frame["amp"]) / 48 if frame else None),
                    "adjacent_change": (self.history[-1]["adjacent_change"] if self.history else None),
                    "motion_score": analysis.get("motion_score"),
                    "changed_bins": analysis.get("changed_bins"), "motion_candidate": candidate,
                    "calibration": self.calibration, "calibration_frames": calibration_frames,
                    "calibration_required": REQUIRED_BASELINE,
                    "high_receive_level_warning": bool(frame and frame["rssi"] >= -5),
                    "phase_available": False, "position_available": False,
                    "recording_path": str(self.recording), "recording_bytes": self.record_bytes,
                    "recording_full": self.recording_full,
                    "annotations": list(self.annotations),
                    "label_counts": self.label_counts(),
                    "history": list(self.history)}

    def current_features(self):
        if len(self.vectors) < 20 or self.last_at is None or time.monotonic() - self.last_at > 1:
            return None
        band_series = []
        for band in range(8):
            indices = range(band * 6, band * 6 + 6)
            band_series.append([sum(row[i] for i in indices) / 6 for row in self.vectors])
        features = {}
        for band, values in enumerate(band_series):
            mean = sum(values) / len(values)
            spread = (sum((value - mean) ** 2 for value in values) / len(values)) ** 0.5
            scale = max(mean, 1.0)
            features[f"band{band}_relative_spread"] = spread / scale
            features[f"band{band}_signed_trend"] = (values[-1] - values[0]) / scale
        return features

    def annotate(self, layer: str, direction: str):
        if layer not in {"above_device", "device_level", "below_device"} or direction not in {"N","NE","E","SE","S","SW","W","NW"}:
            return False, "unsupported manual label"
        with self.lock:
            if self.calibration != "ready":
                return False, "calibrate an intentionally empty scene first"
            features = self.current_features()
            if features is None:
                return False, "need 20 fresh CSI frames before accepting a label"
            now = time.time_ns()
            item = {"timestamp_ns": now, "layer": layer, "direction": direction,
                    "features": features, "rx": self.latest["raw"]["rx"],
                    "ap": self.latest["raw"]["ap"], "channel": self.latest["raw"]["ch"],
                    "motion_score": self.latest["analysis"].get("motion_score")}
            self.annotation_path.parent.mkdir(parents=True, exist_ok=True)
            with self.annotation_path.open("a", encoding="utf-8") as output:
                output.write(json.dumps(item, separators=(",", ":")) + "\n")
            self.annotations.append(item)
            return True, "manual label recorded; classifier remains experimental"

    def label_counts(self):
        counts = {}
        try:
            rows = self.annotation_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            rows = []
        for line in rows:
            try: row = json.loads(line)
            except json.JSONDecodeError: continue
            key = f"{row.get('layer')}:{row.get('direction')}"
            counts[key] = counts.get(key, 0) + 1
        return counts


def serial_worker(port: str, state: LiveState, stop: threading.Event):
    try:
        import serial
    except ImportError:
        state.status = "pyserial is missing; install it with python3 -m pip install pyserial"
        return
    while not stop.is_set():
        stream = None
        try:
            serial_options = {"exclusive": True} if os.name == "posix" else {}
            stream = serial.Serial(port=None, baudrate=115200, timeout=1,
                                   dsrdtr=False, rtscts=False, **serial_options)
            stream.dtr = False
            stream.rts = False
            stream.port = port
            stream.open()
            stream.reset_input_buffer()
            state.status = f"serial receiver open on {port}; waiting for CSI"
            while not stop.is_set():
                line = stream.readline()
                if line:
                    state.ingest_line(line)
        except Exception as error:
            state.status = f"serial unavailable on {port}: {error}; retrying"
            state.quality, state.quality_reason = "unavailable", "receiver serial connection unavailable"
            stop.wait(2.0)
        finally:
            if stream is not None:
                try: stream.close()
                except Exception: pass


def handler_for(state: LiveState):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            print("ruview-classic:", fmt % args, file=sys.stderr)

        def do_GET(self):
            path = unquote(urlsplit(self.path).path)
            root_route = path == "/"
            if path == "/ws/sensing":
                serve_sensing_websocket(self, state)
                return
            if path in ("/api/state", "/api/classic-esp32/state"):
                body = json.dumps(state.snapshot(), separators=(",", ":")).encode()
                self.send_response(200); self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store"); self.send_header("Content-Length", str(len(body)))
                self.end_headers(); self.wfile.write(body); return
            if path == "/classic-esp32":
                file_path = UI
            else:
                relative = "index.html" if path == "/" else path.lstrip("/")
                if relative.startswith("ui/"):
                    relative = relative[3:]
                file_path = (UI_ROOT / relative).resolve()
                if file_path != UI_ROOT and UI_ROOT not in file_path.parents:
                    self.send_error(404); return
            if file_path.is_file():
                body = file_path.read_bytes()
                if root_route:
                    app_script = b'<script type="module" src="app.js"></script>'
                    default_tab = b'<script>if (!location.hash) location.hash = "#sensing";</script>'
                    body = body.replace(app_script, default_tab + app_script)
                content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
                if content_type.startswith("text/") or content_type in ("application/javascript", "application/json"):
                    content_type += "; charset=utf-8"
                self.send_response(200); self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-cache"); self.send_header("Content-Length", str(len(body)))
                self.end_headers(); self.wfile.write(body); return
            self.send_error(404)

        def do_POST(self):
            path = urlsplit(self.path).path
            if path == "/api/annotate":
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if size > 1024: raise ValueError("request too large")
                    request = json.loads(self.rfile.read(size))
                    accepted, detail = state.annotate(request.get("layer", ""), request.get("direction", ""))
                    body = json.dumps({"accepted": accepted, "detail": detail}).encode()
                    self.send_response(200 if accepted else 409); self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
                except (ValueError, json.JSONDecodeError, AttributeError) as error:
                    body = str(error).encode(); self.send_response(400); self.send_header("Content-Length", str(len(body)))
                    self.end_headers(); self.wfile.write(body)
                return
            if path not in ("/api/calibrate", "/api/classic-esp32/calibrate"):
                self.send_error(404); return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if size > 1024: raise ValueError("request too large")
                action = json.loads(self.rfile.read(size)).get("action")
                if action == "start": state.start_calibration()
                elif action == "clear": state.clear_calibration()
                else: raise ValueError("action must be start or clear")
                body = json.dumps(state.snapshot()).encode()
                self.send_response(200); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            except (ValueError, json.JSONDecodeError, AttributeError) as error:
                body = str(error).encode()
                self.send_response(400); self.send_header("Content-Length", str(len(body)))
                self.end_headers(); self.wfile.write(body)
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", required=True, help="receiver serial port, e.g. /dev/ttyUSB0")
    parser.add_argument("--bind", default="127.0.0.1", help="use 0.0.0.0 to view from another LAN device")
    parser.add_argument("--http-port", type=int, default=8088)
    parser.add_argument("--record", type=Path, default=Path("captures/ruview-classic-live.jsonl"))
    parser.add_argument("--record-max-mb", type=int, default=64,
                        help="stop appending after this size; existing captures are never overwritten")
    args = parser.parse_args()
    if args.record_max_mb < 1:
        parser.error("--record-max-mb must be at least 1")
    state = LiveState(args.record, args.record_max_mb)
    stop = threading.Event()
    worker = threading.Thread(target=serial_worker, args=(args.serial, state, stop), daemon=True)
    worker.start()
    server = ThreadingHTTPServer((args.bind, args.http_port), handler_for(state))
    print(f"RuView Classic ESP32 Amplitude Lab: http://{args.bind}:{args.http_port}/")
    print(f"Serial: {args.serial} · recording: {args.record} · cap: {args.record_max_mb} MiB")
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown(); stop.set(); worker.join(timeout=2); state.close()


if __name__ == "__main__":
    main()

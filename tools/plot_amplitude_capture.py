#!/usr/bin/env python3
"""Plot measured amplitude-only ESP32 capture records from bridge JSONL."""
import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt


def load(path):
    rows = []
    for line in Path(path).open(encoding="utf-8"):
        record = json.loads(line)
        if record.get("record_type") == "classic-esp32-amplitude-only-v1":
            rows.append(record)
    if not rows:
        raise SystemExit(f"no valid CSI amplitude records in {path}")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--experiment", default="NF-RV-HW-002")
    args = parser.parse_args()
    rows = load(args.capture)
    t0 = rows[0]["host_time_ns"]
    seconds = [(row["host_time_ns"] - t0) / 1e9 for row in rows]
    vectors = [row["raw"]["amp"] for row in rows]
    mean_amp = [sum(v) / len(v) for v in vectors]
    adjacent = [float("nan")] + [
        sum(abs(a - b) for a, b in zip(vectors[i - 1], vectors[i])) / len(vectors[i])
        for i in range(1, len(vectors))
    ]
    rssi = [row["raw"]["rssi"] for row in rows]

    fig, axes = plt.subplots(3, 1, figsize=(10, 7.2), sharex=True, constrained_layout=True)
    fig.suptitle(f"{args.experiment} · measured colocated ESP32 CSI stream\n"
                 f"{len(rows)} amplitude-only frames; uncontrolled scene; no motion label", fontsize=12)
    axes[0].plot(seconds, mean_amp, color="#37c77a", linewidth=1)
    axes[0].set_ylabel("Mean CSI amplitude\n(raw units)")
    axes[1].plot(seconds, adjacent, color="#e9a53c", linewidth=1)
    axes[1].set_ylabel("Adjacent-frame\nmean |Δ amplitude|\n(raw units)")
    axes[2].plot(seconds, rssi, color="#69b7e8", linewidth=1)
    axes[2].set_ylabel("Receiver RSSI\n(dBm)")
    axes[2].set_xlabel("Elapsed capture time (s, host clock)")
    for axis in axes:
        axis.grid(True, alpha=0.25)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.output, dpi=160)
    fig.savefig(args.output.with_suffix(".svg"))
    print(f"wrote {args.output} and {args.output.with_suffix('.svg')} from {len(rows)} physical frames")


if __name__ == "__main__":
    main()

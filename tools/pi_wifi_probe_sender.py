#!/usr/bin/env python3
"""Send controlled unicast UDP probes from a Pi Wi-Fi AP to one ESP station.

The operating system and AP perform normal Wi-Fi transmission. This is not raw
802.11 injection. The receiver's CSI callback measures the received AP frames.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import socket
import struct
import subprocess
import sys
import time


def run_ip(*args: str):
    result = subprocess.run(["ip", "-j", *args], check=True, capture_output=True, text=True)
    return json.loads(result.stdout)


def interface_ipv4(interface: str) -> ipaddress.IPv4Interface:
    for record in run_ip("addr", "show", "dev", interface):
        for item in record.get("addr_info", []):
            if item.get("family") == "inet":
                return ipaddress.IPv4Interface(f"{item['local']}/{item['prefixlen']}")
    raise RuntimeError(f"{interface} has no IPv4 address; start its isolated AP first")


def receiver_target(interface: str, local: ipaddress.IPv4Interface, requested: str | None):
    if requested:
        target = ipaddress.ip_address(requested)
        if target.version != 4 or target not in local.network or target == local.ip:
            raise ValueError(f"receiver target must be a different IPv4 address in {local.network}")
        return str(target)
    candidates = []
    for record in run_ip("neigh", "show", "dev", interface):
        address = ipaddress.ip_address(record["dst"])
        state_value = record.get("state", [])
        states = {state_value} if isinstance(state_value, str) else set(state_value)
        if (address.version == 4 and address in local.network and address != local.ip
                and record.get("lladdr") and not states.intersection({"FAILED", "INCOMPLETE"})):
            candidates.append(str(address))
    candidates = sorted(set(candidates))
    if len(candidates) != 1:
        raise RuntimeError(f"expected one ESP station on {interface}; found {candidates or 'none'}; pass --target if there are multiple")
    return candidates[0]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", default="wlan1", help="dedicated Pi AP interface")
    parser.add_argument("--target", help="ESP station IPv4; auto-detected when exactly one AP neighbor exists")
    parser.add_argument("--port", type=int, default=47000)
    parser.add_argument("--rate", type=float, default=40.0, help="probe datagrams per second (5–100)")
    args = parser.parse_args()
    if not 5 <= args.rate <= 100 or not 1 <= args.port <= 65535:
        parser.error("rate must be 5–100 Hz and port must be 1–65535")
    interval = 1.0 / args.rate
    sequence = 0
    sock = None
    local = None
    target = None
    next_send = 0.0
    report_at = 0.0
    setup_report_at = 0.0
    try:
        while True:
            now = time.monotonic()
            if sock is None:
                try:
                    local = interface_ipv4(args.interface)
                    target = receiver_target(args.interface, local, args.target)
                    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    sock.bind((str(local.ip), 0))
                    next_send = now
                    report_at = now + 5.0
                    print(f"Pi Wi-Fi CSI probe: {local.ip} -> {target}:{args.port} at {args.rate:g} Hz; Ctrl-C to stop")
                except (RuntimeError, ValueError, subprocess.CalledProcessError,
                        KeyError, OSError) as error:
                    if now >= setup_report_at:
                        print(f"probe waiting for AP/receiver: {error}", file=sys.stderr)
                        setup_report_at = now + 5.0
                    time.sleep(1.0)
                    continue
            if now < next_send:
                time.sleep(next_send - now)
            sequence = (sequence + 1) & 0xFFFFFFFF
            payload = struct.pack("!4sIQ", b"NFP1", sequence, time.monotonic_ns())
            payload += bytes(64 - len(payload))
            try:
                sock.sendto(payload, (target, args.port))
            except OSError as error:
                print(f"probe link lost; reconnecting: {error}", file=sys.stderr)
                sock.close()
                sock = None
                time.sleep(1.0)
                continue
            next_send += interval
            now = time.monotonic()
            if now >= report_at:
                print(f"sent={sequence} target={target}:{args.port}")
                report_at = now + 5.0
    except KeyboardInterrupt:
        print(f"stopped after {sequence} probes")
    finally:
        if sock is not None:
            sock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

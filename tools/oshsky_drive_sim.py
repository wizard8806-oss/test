"""Bench-only four-address RTU responder for the Oshsky r1m/r1q poll.

No arguments: test in memory. The optional serial mode requires a dedicated
adapter on an isolated test rig with no actual drives or loads connected.
This tool never initiates queries, sends commands, or acknowledges writes.
"""
import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
import struct
import sys
import time

# FC03 addresses are zero-based on the wire. All drives report standstill.
# PDU 0x1000..06 = state, fault, setpoint, frequency, two unused words, current.
STANDSTILL = (3, 0, 500, 0, 0, 0, 0)
BLOCKS = {
    **{(unit, 0x1000, 7): STANDSTILL for unit in range(1, 5)},
    **{(unit, 0x100e, 1): (350,) for unit in range(1, 5)},
    **{(unit, 0x1008, 1): (282 + unit,) for unit in (1, 2)},
    **{(unit, 0x1012, 1): (0,) for unit in range(1, 5)},
    (1, 0x1010, 1): (0,),
    (1, 0xf001, 1): (8,),
    (4, 0xf001, 1): (8,),
}


class UnexpectedFrame(ValueError):
    pass


def with_crc(payload):
    value = 0xffff
    for byte in payload:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0xa001 if value & 1 else 0)
    return payload + struct.pack("<H", value)


def answer(frame):
    if len(frame) != 8:
        raise UnexpectedFrame(f"request length {len(frame)}/8")
    if with_crc(frame[:6]) != frame:
        raise UnexpectedFrame("request CRC mismatch")
    unit, fn, address, count = struct.unpack(">BBHH", frame[:6])
    if fn != 3 or (unit, address, count) not in BLOCKS:
        raise UnexpectedFrame("outside the r1m/r1q read table")
    words = BLOCKS[unit, address, count]
    return with_crc(bytes((unit, 3, len(words)*2)) + struct.pack(f">{len(words)}H", *words))


def self_test():
    if with_crc(bytes.fromhex("01030000000a"))[-2:] != bytes.fromhex("c5cd"):
        raise RuntimeError("CRC self-test failed")
    for (unit, address, count), words in BLOCKS.items():
        req = with_crc(struct.pack(">BBHH", unit, 3, address, count))
        data = answer(req)
        if (len(data) != 5 + 2*count or data[:3] != bytes([unit, 3, 2*count])
                or with_crc(data[:-2]) != data or struct.unpack(f">{count}H", data[3:-2]) != words):
            raise RuntimeError("Invalid block")
    for bad in (b"", req[:-1], req + b"X", with_crc(bytes.fromhex("010610000001"))):
        try:
            answer(bad)
        except UnexpectedFrame:
            continue
        raise RuntimeError("Unexpected frame accepted")


# Seconds from start, inclusive to exclusive, 0 means all four drives.
# Explicit opt-in from a guarded bench runner only. No CLI option.
OUTAGES = ((16, 28, 3), (43, 55, 1), (70, 82, 2), (97, 109, 4), (124, 136, 0))


def listen(port, log, seconds, quiet_s, *, frame_timeout_s=0.030, loss_trial=False):
    """Use one unshared port. Abort on unknown, partial or overlapping traffic."""
    if loss_trial is not False and (loss_trial is not True or seconds != 150
                                   or quiet_s != 0.100 or frame_timeout_s != 0.030):
        raise ValueError("invalid loss trial")
    writer = csv.writer(log)
    writer.writerow(("utc", "elapsed_ms", "unit", "address_hex", "count", "status",
                     "snapshot_interval_ms"))
    log.flush()
    start = time.monotonic()
    last = {}
    counts = Counter()
    while time.monotonic() - start < seconds:
        # A pySerial timeout applies to the entire read. Start the budget for
        # the seven remaining bytes only once the first byte has arrived.
        first = port.read(1)
        if not first:
            continue
        first_seen = time.monotonic()
        frame = first + port.read(7)
        now = time.monotonic()
        stamp = (datetime.now(timezone.utc).isoformat(), round((now-start)*1000))
        try:
            response = answer(frame)
            if now - first_seen > frame_timeout_s:
                raise UnexpectedFrame("request assembly timeout")
            time.sleep(quiet_s)
            if port.in_waiting:
                raise UnexpectedFrame("traffic before response")
        except UnexpectedFrame as exc:
            writer.writerow((*stamp, "", "", "", str(exc), ""))
            log.flush()
            raise
        if time.monotonic() - start >= seconds:
            break
        unit, _, address, count = struct.unpack(">BBHH", frame[:6])
        if loss_trial:
            # Deliberate silence applies only to a complete, validated request.
            if any(a <= now-start < b and target in (0, unit) for a, b, target in OUTAGES):
                writer.writerow((*stamp, unit, f"{address:04X}", count, "silent", ""))
                log.flush()
                continue
            send_at = time.monotonic()
            if send_at - start >= seconds:
                break
            if send_at - first_seen > 0.130:
                raise UnexpectedFrame("reply deadline exceeded")
        if port.write(response) != len(response):
            raise OSError("Incomplete reply")
        interval = ""
        if address == 0x1000:
            counts[unit] += 1
            if unit in last:
                interval = round((now-last[unit])*1000)
            last[unit] = now
        writer.writerow((*stamp, unit, f"{address:04X}", count, "sent", interval))
        log.flush()
    return [counts[i] for i in range(1, 5)]


def serial_module():
    # A portable copy may carry the unmodified official pySerial 3.5 wheel.
    wheel = Path(__file__).with_name("pyserial-3.5-py2.py3-none-any.whl")
    if wheel.exists():
        if hashlib.sha256(wheel.read_bytes()).hexdigest() != (
                "c4451db6ba391ca6ca299fb3ec7bae67a5c55dde170964c7a14ceefec02f2cf0"):
            raise RuntimeError("Unexpected pySerial package")
        sys.path.insert(0, str(wheel))
    import serial
    return serial


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isolated-bench", action="store_true")
    parser.add_argument("--port", help="Dedicated Windows USB-RS485 port, COM number required")
    parser.add_argument("--baud", type=int, choices=(1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200))
    parser.add_argument("--format", choices=("8N1", "8N2", "8E1", "8O1", "8E2", "8O2"))
    parser.add_argument("--seconds", type=int, default=120)
    parser.add_argument("--log", type=Path)
    args = parser.parse_args(argv)
    self_test()
    if not args.isolated_bench:
        if any((args.port, args.baud, args.format, args.log)):
            parser.error("No connection without --isolated-bench")
        print(f"OK: {len(BLOCKS)} read blocks, units 1-4. No serial port opened.")
        return
    if (not re.fullmatch(r"COM[1-9][0-9]{0,2}", args.port or "")
            or not args.baud or not args.format or not args.log or not 1 <= args.seconds <= 300):
        parser.error("Specify COM port, baud, format, a new CSV and 1..300 seconds")
    serial = serial_module()
    parity = args.format[1]
    stop = int(args.format[2])
    char_bits = 1 + 8 + (parity != "N") + stop
    quiet = max(0.00175, 3.5*char_bits/args.baud)
    # Leave room for USB delivery, with a finite wait even at low baud rates.
    frame_timeout = max(0.030, 7*char_bits/args.baud + 0.020)
    print("ISOLATED BENCH ONLY. Four simulated drives. Ctrl+C to close.")
    with args.log.open("x", newline="", encoding="utf-8") as log:
        with serial.Serial(args.port, args.baud, bytesize=8, parity=parity, stopbits=stop,
                           timeout=frame_timeout, write_timeout=0.2) as port:
            counts = listen(port, log, args.seconds, quiet, frame_timeout_s=frame_timeout)
    print("Snapshot replies sent to the bench PLC, units 1-4:", counts)
    if not all(counts):
        raise SystemExit("Missing one or more units")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit("Closed by operator")
    except (OSError, UnexpectedFrame, RuntimeError) as exc:
        raise SystemExit(f"Stopped: {exc}")

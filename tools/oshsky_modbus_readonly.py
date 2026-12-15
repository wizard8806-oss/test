"""Export the reviewed 117-tag map and test an alternative, FC03-only scan.

No OPC server activation, configuration edits, PLC writes, or service changes.
The simulator and real Gateway use explicitly different CLI modes/ports.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys
import time

from build_oshsky_remote_opc import validate_remote_tags
from review_masteropc_process_tags_01 import review


SCHEMA = "oshsky-fc03-scan-v1"
WRITERS = {"PressureSP_Command": 2100, "ResetScadaPrepare": 3792,
           "ResetScadaConfirm": 3793, "RemotePrepare": 3640, "RemoteConfirm": 3641}
COUNTERS = {f"Pump{i + 1}RunMinutes": 2200 + i * 2 for i in range(4)}
MAX_REGISTERS = 28
MAX_GAP = 16
FRESHNESS_SECONDS = 15


def utc_now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def register_count(tag):
    return 2 if tag.get("device_type") == "uint32" else 1


def supported_source(name, address, device_type):
    if name in COUNTERS:
        return address == COUNTERS[name] and device_type == "uint32"
    return device_type == "uint16"


def read_blocks(tags):
    """Group raw PDU addresses; gap means the number of unused registers."""
    blocks = []
    for tag in sorted(tags, key=lambda entry: entry["address"]):
        address = tag["address"]
        end = address + register_count(tag)
        if (blocks and end - blocks[-1]["address"] <= MAX_REGISTERS
                and address - (blocks[-1]["address"] + blocks[-1]["count"]) <= MAX_GAP):
            blocks[-1]["count"] = max(blocks[-1]["count"], end - blocks[-1]["address"])
        else:
            blocks.append({"address": address, "count": register_count(tag)})
    return blocks


def validate_plan(plan):
    if plan.get("schema") != SCHEMA or plan.get("read_only") is not True:
        raise ValueError("Expected the FC03-only plan schema")
    if (plan.get("max_registers"), plan.get("max_gap")) != (28, 16):
        raise ValueError("The reviewed block/gap limits must stay 28/16")
    if not re.fullmatch(r"[0-9a-f]{64}", plan.get("source_sha256", "")):
        raise ValueError("Missing source fingerprint")
    tags = plan.get("tags", [])
    if len(tags) != 117:
        raise ValueError("Expected all 117 source tags")
    names = set()
    actual_writers = {}
    actual_counters = {}
    for tag in tags:
        name, address = tag.get("name", ""), tag.get("address")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,99}", name) or name in names:
            raise ValueError("Duplicate or incompatible tag identifier")
        names.add(name)
        if type(address) is not int or not 0 <= address <= 65535:
            raise ValueError("Invalid holding-register PDU address")
        if not supported_source(name, address, tag.get("device_type")) or tag.get("test_access") != "ReadOnly":
            raise ValueError("The test supports only reviewed read-only holding-register types")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,30}", tag.get("source_type", "")):
            raise ValueError("Unrecognized source datatype identifier")
        if tag.get("source_access") not in ("ReadOnly", "ReadWrite"):
            raise ValueError("Unrecognized source access")
        if tag["source_access"] == "ReadWrite":
            actual_writers[name] = address
        if tag["device_type"] == "uint32":
            actual_counters[name] = address
    if actual_writers != WRITERS:
        raise ValueError("The five original writable endpoints differ")
    if actual_counters != COUNTERS:
        raise ValueError("The four two-register runtime counters differ")
    if plan.get("blocks") != read_blocks(tags):
        raise ValueError("Read blocks do not match the bounded address plan")
    return plan


def export_plan(source, expected_sha):
    source = Path(source)
    if source.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Source MBP is larger than the supported limit")
    expected_sha = expected_sha.lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
        raise ValueError("An exact source SHA-256 is required")
    if hashlib.sha256(source.read_bytes()).hexdigest() != expected_sha:
        raise ValueError("Source MBP SHA-256 does not match")
    rows = review(source)["codex_tags"]
    if len(rows) != 117:
        raise ValueError("Expected exactly 117 codex tags in the private MBP")
    native = {}
    tags = []
    for row in rows:
        name = row["path"].rsplit(".", 1)[-1]
        if name in native:
            raise ValueError("Duplicate codex basename")
        native[name] = row
        address_text = row.get("Address", "")
        if not re.fullmatch(r"[0-9]{1,5}", address_text):
            raise ValueError("Unexpected address syntax")
        address = int(address_text)
        if (row.get("Region") != "HOLDING_REGISTERS"
                or not supported_source(name, address, row.get("TypeInDevice"))
                or row.get("TegCalculation") != "False"
                or row.get("Enabled", "True") != "True"):
            raise ValueError("Expected enabled, unscaled holding-register source tags")
        try:
            unscaled = Decimal(row.get("KoffA", "1")) == 1 and Decimal(row.get("KoffB", "0")) == 0
        except InvalidOperation:
            unscaled = False
        if not unscaled:
            raise ValueError("Unexpected scaling or address syntax")
        tags.append(dict(name=name, address=address, device_type=row["TypeInDevice"],
                         source_type=row.get("Type", ""), source_access=row.get("Access"),
                         test_access="ReadOnly"))
    validate_remote_tags(native)
    tags.sort(key=lambda t: (t["address"], t["name"]))
    return validate_plan(dict(schema=SCHEMA, read_only=True, source_sha256=expected_sha,
                              max_registers=28, max_gap=16, tags=tags, blocks=read_blocks(tags)))


def select_32(plan):
    """Cover read blocks first, then changing/quality markers; never a 117-tag claim."""
    def priority(tag):
        name = tag["name"].lower()
        score = (0 if "heartbeat" in name else
                 1 if any(k in name for k in ("version", "mode", "runmask")) else
                 2 if any(k in name for k in ("sequence", "ownfresh", "counter")) else
                 3 if any(k in name for k in ("alarm", "pressure")) else 4)
        return score, tag["address"], tag["name"]
    ranked = sorted(plan["tags"], key=priority)
    chosen = []
    for block in plan["blocks"]:
        candidates = [t for t in ranked if block["address"] <= t["address"] < block["address"] + block["count"]]
        if len(chosen) < 32:
            chosen.append(candidates[0])
    for tag in ranked:
        if tag not in chosen and len(chosen) < 32:
            chosen.append(tag)
    return sorted(chosen, key=lambda t: (t["address"], t["name"]))


def write_map(path, tags):
    """A vendor-neutral migration worksheet, not an invented arOPC import format."""
    with Path(path).open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=("name", "address", "device_type", "source_type",
                                               "source_access", "test_access"))
        writer.writeheader()
        writer.writerows(tags)


def crc16(data):
    value = 0xFFFF
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0xA001 if value & 1 else 0)
    return value


class ProtocolError(Exception):
    pass


class MainOwnershipError(ProtocolError):
    pass


def recv_exact(sock, count, deadline):
    chunks = bytearray()
    while len(chunks) < count:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Request deadline exceeded")
        sock.settimeout(remaining)
        part = sock.recv(count - len(chunks))
        if not part:
            raise ProtocolError("Connection closed during response")
        chunks.extend(part)
    return bytes(chunks)


def fc03(sock, framing, unit, address, count, transaction=1, timeout=5):
    if framing not in ("rtu-over-tcp", "tcp") or not 1 <= unit <= 247:
        raise ValueError("Explicit framing and unicast unit are required")
    if not 0 <= address <= 65535 or not 1 <= count <= 28 or address + count > 65536:
        raise ValueError("Read request exceeds the reviewed address/block limits")
    request = struct.pack(">BBHH", unit, 3, address, count)
    if framing == "rtu-over-tcp":
        request += struct.pack("<H", crc16(request))
    else:
        request = struct.pack(">HHH", transaction, 0, len(request)) + request
    deadline = time.monotonic() + timeout
    sock.settimeout(timeout)
    sock.sendall(request)
    if framing == "rtu-over-tcp":
        head = recv_exact(sock, 3, deadline)
        if head[0] != unit or head[1] not in (3, 0x83):
            raise ProtocolError("Wrong RTU unit/function")
        size = 2 if head[1] == 0x83 else count * 2 + 2
        if head[1] == 3 and head[2] != count * 2:
            raise ProtocolError("Wrong RTU byte count")
        frame = head + recv_exact(sock, size, deadline)
        if crc16(frame[:-2]) != struct.unpack("<H", frame[-2:])[0]:
            raise ProtocolError("RTU CRC mismatch")
        if head[1] == 0x83:
            raise ProtocolError("Modbus exception " + str(head[2]))
        payload = frame[3:-2]
    else:
        head = recv_exact(sock, 7, deadline)
        tx, protocol, size, slave = struct.unpack(">HHHB", head)
        if (tx, protocol, slave) != (transaction, 0, unit) or size not in (3, 3 + count * 2):
            raise ProtocolError("Wrong MBAP transaction/protocol/unit/length")
        body = recv_exact(sock, size - 1, deadline)
        if body[0] == 0x83 and len(body) == 2:
            raise ProtocolError("Modbus exception " + str(body[1]))
        if len(body) != 2 + count * 2 or body[:2] != bytes((3, count * 2)):
            raise ProtocolError("Wrong TCP function/byte count")
        payload = body[2:]
    return list(struct.unpack(">" + "H" * count, payload))


def loopback_address(host):
    address = ipaddress.ip_address(host)
    if address.version != 4 or not address.is_loopback:
        raise ValueError("This bench tool permits only a local IPv4 Gateway/simulator")
    return str(address)


def check_scan_target(host, port, simulator):
    loopback_address(host)
    if simulator:
        if port == 50008:
            raise ValueError("The simulator must not use real Main port 50008")
    elif sys.platform != "win32" or host != "127.0.0.1" or port != 50008:
        raise ValueError("Real scans require Windows and the existing local Main 127.0.0.1:50008")


def windows_owner_check():
    # Read both TCP families without the CIM provider's startup delay.
    executable = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/netstat.exe"
    result = subprocess.run([str(executable), "-ano"], capture_output=True,
                            encoding="ascii", errors="replace", timeout=20, check=True)
    listener_seen = False
    for line in result.stdout.splitlines():
        fields = line.split()
        if not fields or fields[0] != "TCP":
            continue
        if len(fields) != 5 or not fields[4].isdigit():
            raise ValueError("Cannot identify TCP owner")
        _, local, peer, state, _ = fields
        if local in {"0.0.0.0:50008", "127.0.0.1:50008", "[::]:50008", "[::1]:50008"}:
            listener_seen |= state == "LISTENING"
        if peer.endswith(":50008") and state not in {"TIME_WAIT", "CLOSED", "DELETE_TCB"}:
            address = ipaddress.ip_address(peer.rsplit(":", 1)[0].strip("[]"))
            if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
                address = address.ipv4_mapped
            if address.is_loopback:
                raise ValueError("Main already has a client")
    if not listener_seen:
        raise ValueError("Main listener not confirmed")


@contextlib.contextmanager
def main_lease(simulator):
    if simulator:
        yield
        return
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    kernel.CloseHandle.restype = ctypes.c_int
    ctypes.set_last_error(0)
    handle = kernel.CreateMutexW(None, False, "Local\\OshskyReadonlyMain50008")
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    try:
        if error == 183:
            raise ValueError("Another independent Main probe already exists")
        windows_owner_check()
        yield
    finally:
        kernel.CloseHandle(handle)


def capture(plan, host, port, framing, unit, seconds, interval, timeout,
            connect_guard=None, progress=None):
    """One connection/one outstanding request. Never reuse a failed stream."""
    end = time.monotonic() + seconds
    start = end - seconds
    records = []
    connection = None
    cycle = 0
    transaction = 0
    last_notice = start
    try:
        while time.monotonic() < end:
            cycle += 1
            cycle_start = time.monotonic()
            for index, block in enumerate(plan["blocks"]):
                if time.monotonic() >= end:
                    break
                before = time.monotonic()
                row = dict(cycle=cycle, block=index, address=block["address"], count=block["count"],
                           request_elapsed=before - start, ok=False)
                try:
                    if connection is None:
                        if connect_guard is not None:
                            try:
                                connect_guard()
                            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                                raise MainOwnershipError("Main ownership check failed; scan stopped") from exc
                        connection = socket.create_connection((host, port), timeout=timeout)
                        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    transaction = transaction % 65535 + 1
                    row["send_elapsed"] = time.monotonic() - start
                    words = fc03(connection, framing, unit, block["address"], block["count"],
                                 transaction, min(timeout, max(0.001, end - time.monotonic())))
                    row.update(ok=True, words=words)
                except (OSError, ProtocolError, TimeoutError) as exc:
                    row["error"] = type(exc).__name__ + ": " + str(exc)
                    if isinstance(exc, MainOwnershipError):
                        row["fatal"] = True
                    if connection is not None:
                        connection.close()
                    connection = None
                row.update(response_elapsed=time.monotonic() - start, response_utc=utc_now())
                records.append(row)
                if len(records) >= 200000:
                    raise ValueError("Capture record limit exceeded")
                if row.get("fatal"):
                    return records, time.monotonic() - start
                if progress is not None and time.monotonic() - last_notice >= 30:
                    progress(dict(cycles_started=cycle, responses=len(records),
                                  failures=sum(not r["ok"] for r in records)))
                    last_notice = time.monotonic()
                if not row["ok"]:
                    break  # no retry of the failed request on the old stream
            pause = min(end - time.monotonic(), cycle_start + interval - time.monotonic())
            if pause > 0:
                time.sleep(pause)
    except KeyboardInterrupt:
        pass
    finally:
        if connection is not None:
            connection.close()
    return records, time.monotonic() - start


def summarize(plan, records, elapsed):
    by_tag = {}
    for tag in plan["tags"]:
        samples = []
        for row in records:
            offset = tag["address"] - row["address"]
            width = register_count(tag)
            if row["ok"] and 0 <= offset and offset + width <= row["count"]:
                samples.append((row["response_elapsed"], tuple(row["words"][offset:offset + width])))
        times = [s[0] for s in samples]
        gaps = [times[0]] + [b - a for a, b in zip(times, times[1:])] + [elapsed - times[-1]] if times else []
        changes = [b for a, b in zip(samples, samples[1:]) if a[1] != b[1]]
        change_times = [times[0]] + [point[0] for point in changes] if times else []
        unchanged = ([b - a for a, b in zip(change_times, change_times[1:])] +
                     [elapsed - change_times[-1]]) if change_times else []
        by_tag[tag["name"]] = dict(samples=len(times), changes=len(changes),
                                    max_observed_silence_seconds=max(gaps) if gaps else None,
                                    max_observed_unchanged_span_seconds=max(unchanged) if unchanged else None,
                                    final_sample_age_seconds=elapsed - times[-1] if times else None)
    cycles = {}
    for row in records:
        cycles.setdefault(row["cycle"], []).append(row)
    complete = sum(len(rows) == len(plan["blocks"]) and all(r["ok"] for r in rows)
                   for rows in cycles.values())
    round_trips = [r["response_elapsed"] - r["send_elapsed"] for r in records
                   if r["ok"] and "send_elapsed" in r]
    return dict(scope="Raw FC03 scan; not OPC/Client or command acceptance", elapsed_seconds=elapsed,
                requests=len(records), failures=sum(not r["ok"] for r in records), complete_cycles=complete,
                blocks_per_cycle=len(plan["blocks"]), original_tag_count=len(plan["tags"]),
                max_successful_request_seconds=max(round_trips) if round_trips else None,
                freshness_seconds=15, tags=by_tag)


# Observed tx -> rx times only, in request order. The client supplies all
# inter-request waits. Source: oshsky-antenna-50684ff/intervals/control.csv,
# periods starting at 542288, 551317 and 572718 ms. Verified in the tests.
REPLAY_1633_MS = (
    281, 347, 724, 398, 250, 370, 339, 282, 406, 294, 349, 370, 388, 260, 478, 385, 281, 492,
    623, 883, 486, 375, 397, 1250, 939, 4132, 1190, 1545, 1107, 640, 515, 547, 2745, 1751, 316, 327,
    250, 343, 267, 300, 250, 298, 269, 297, 305, 294, 281, 322, 313, 257, 250, 333, 252, 303,
)


def simulator_reply(request, framing, unit, *, sample_offset=0):
    if framing == "rtu-over-tcp":
        if len(request) != 8 or crc16(request[:-2]) != struct.unpack("<H", request[-2:])[0]:
            raise ProtocolError("Invalid simulated RTU request")
        pdu = request[:-2]
    else:
        tx, protocol, size = struct.unpack(">HHH", request[:6])
        if len(request) != 12 or protocol != 0 or size != 6:
            raise ProtocolError("Invalid simulated MBAP request")
        pdu = request[6:]
    slave, function, address, count = struct.unpack(">BBHH", pdu)
    if slave != unit:
        raise ProtocolError("Wrong simulator unit")
    if function != 3:
        body = bytes((unit, function | 0x80, 1))  # every write is refused
    elif not 1 <= count <= 28 or address + count > 65536:
        body = bytes((unit, 0x83, 3))
    else:
        words = [((address + i) * 17 + 7 + sample_offset) & 0xFFFF for i in range(count)]
        body = bytes((unit, 3, 2 * count)) + struct.pack(">" + "H" * count, *words)
    if framing == "rtu-over-tcp":
        return body + struct.pack("<H", crc16(body))
    return struct.pack(">HHH", tx, 0, len(body)) + body


def serve_simulator(host, port, framing, unit, seconds, output, *, replay_1633=False):
    loopback_address(host)
    if port == 50008:
        raise ValueError("Simulator port must differ from Main50008")
    if replay_1633 and (host, framing, unit) != ("127.0.0.1", "rtu-over-tcp", 1):
        raise ValueError("16:33 replay requires local RTU-over-TCP, unit 1")
    with socket.socket() as listener, Path(output).open("x", encoding="utf-8") as log:
        listener.bind((host, port))
        if listener.getsockname()[1] == 50008:
            raise ValueError("System assigned reserved Main port")
        listener.listen(1)
        listener.settimeout(0.5)
        header = dict(scope="SIMULATOR ONLY; address pattern is not PLC data",
                      host=host, port=listener.getsockname()[1], framing=framing)
        if replay_1633:
            header.update(replay="16:33 by ordinal; synthetic changing words",
                          expected_reads=len(REPLAY_1633_MS))
        ordinal = 0
        print(json.dumps(header), flush=True)
        log.write(json.dumps(header) + "\n")
        log.flush()
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                client, _ = listener.accept()
            except socket.timeout:
                continue
            with client:
                while time.monotonic() < end:
                    try:
                        request = recv_exact(client, 8 if framing == "rtu-over-tcp" else 12,
                                             min(end, time.monotonic() + 5))
                        response = simulator_reply(request, framing, unit,
                                                   sample_offset=ordinal + 1 if replay_1633 else 0)
                        function = request[1 if framing == "rtu-over-tcp" else 7]
                        start = 2 if framing == "rtu-over-tcp" else 8
                        address, count = struct.unpack_from(">HH", request, start)
                        row = dict(utc=utc_now(), function=function, address=address, count=count,
                                   unsupported_function=function != 3,
                                   write_refused=function in (5, 6, 15, 16, 22, 23),
                                   response_exception=bool(response[1 if framing == "rtu-over-tcp" else 7] & 0x80))
                        if not replay_1633:
                            log.write(json.dumps(row) + "\n")
                            log.flush()
                            client.sendall(response)
                            continue
                        if not row["response_exception"]:
                            delay_ms = REPLAY_1633_MS[ordinal]
                            if time.monotonic() + delay_ms / 1000 >= end:
                                raise TimeoutError("Simulation window exhausted")
                            time.sleep(delay_ms / 1000)
                            ordinal += 1
                            row.update(ordinal=ordinal, target_delay_ms=delay_ms)
                        client.sendall(response)
                        row["sent_utc"] = utc_now()
                        log.write(json.dumps(row) + "\n")
                        log.flush()
                        if row["response_exception"]:
                            raise ProtocolError("Replay accepts only valid reads")
                        if ordinal == len(REPLAY_1633_MS):
                            return
                    except (OSError, ProtocolError, TimeoutError) as exc:
                        log.write(json.dumps(dict(utc=utc_now(), error=type(exc).__name__)) + "\n")
                        log.flush()
                        if replay_1633:
                            raise
                        break
        if replay_1633:
            raise TimeoutError(f"Only {ordinal} of {len(REPLAY_1633_MS)} reads completed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    export = sub.add_parser("export", help="Offline, non-overwriting 117-tag map export")
    export.add_argument("--profile", type=Path, required=True)
    export.add_argument("--source-sha256", required=True)
    export.add_argument("--plan", type=Path, required=True)
    export.add_argument("--map-csv", type=Path, required=True)
    export.add_argument("--selection32-csv", type=Path, required=True)
    for name in ("scan", "simulate"):
        p = sub.add_parser(name)
        p.add_argument("--host", required=True)
        p.add_argument("--port", type=int, required=True)
        p.add_argument("--framing", choices=("rtu-over-tcp", "tcp"), required=True)
        p.add_argument("--unit", type=int, default=1)
        p.add_argument("--seconds", type=float, default=900 if name == "scan" else 120)
        p.add_argument("--out", type=Path, required=True)
        if name == "scan":
            p.add_argument("--plan", type=Path, required=True)
            p.add_argument("--interval", type=float, default=1)
            p.add_argument("--timeout", type=float, default=5)
            p.add_argument("--simulator", action="store_true")
        else:
            p.add_argument("--replay-1633", action="store_true",
                           help="One local simulation of 54 recorded response delays, synthetic values")
    args = parser.parse_args()
    if args.action == "export":
        targets = (args.plan, args.map_csv, args.selection32_csv)
        if len({p.resolve() for p in targets}) != 3 or any(p.exists() for p in targets):
            raise ValueError("Three distinct new output paths are required")
        plan = export_plan(args.profile, args.source_sha256)
        with args.plan.open("x", encoding="utf-8") as out:
            out.write(json.dumps(plan, indent=2) + "\n")
        write_map(args.map_csv, plan["tags"])
        write_map(args.selection32_csv, select_32(plan))
        print(json.dumps(dict(tags=117, test_writers=0, blocks=len(plan["blocks"]),
                              map_format="vendor-neutral; not native arOPC CSV")))
        return
    port_valid = 0 <= args.port < 65536 if args.action == "simulate" else 0 < args.port < 65536
    if not 0 < args.seconds <= 1800 or not 1 <= args.unit <= 247 or not port_valid:
        raise ValueError("Invalid duration/unit/port bounds")
    if args.action == "simulate":
        serve_simulator(args.host, args.port, args.framing, args.unit, args.seconds, args.out,
                        replay_1633=args.replay_1633)
        return
    if not 0.01 <= args.interval <= 10 or not 0.01 <= args.timeout <= 5:
        raise ValueError("Invalid poll/timeout bounds")
    if not args.simulator and (args.interval != 1 or args.timeout != 5 or args.unit != 1):
        raise ValueError("Real Main tests preserve unit1, 1000ms period and 5000ms timeout")
    if args.plan.stat().st_size > 1024 * 1024:
        raise ValueError("Oversized scan plan")
    plan = validate_plan(json.loads(args.plan.read_text(encoding="utf-8")))
    check_scan_target(args.host, args.port, args.simulator)
    with main_lease(args.simulator), args.out.open("x", encoding="utf-8") as output:
        header = dict(kind="header", schema=SCHEMA, start_utc=utc_now(), read_only=True,
                      simulator=args.simulator, framing=args.framing, unit=args.unit,
                      source_sha256=plan["source_sha256"], blocks=plan["blocks"],
                      plan_sha256=hashlib.sha256(args.plan.read_bytes()).hexdigest())
        output.write(json.dumps(header) + "\n")
        output.flush()
        print("Simulator-only FC03 scan started; real Main is not used." if args.simulator else
              "FC03-only scan started; keep the original Main poller disconnected.", flush=True)
        records, elapsed = capture(plan, args.host, args.port, args.framing, args.unit,
                                   args.seconds, args.interval, args.timeout,
                                   connect_guard=None if args.simulator else windows_owner_check,
                                   progress=lambda row: print(json.dumps(row), flush=True))
        for row in records:
            output.write(json.dumps(dict(kind="response", **row)) + "\n")
        result = summarize(plan, records, elapsed)
        output.write(json.dumps(dict(kind="summary", **result)) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "tags"}), flush=True)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(type(exc).__name__ + ": " + str(exc), file=sys.stderr)
        sys.exit(2)

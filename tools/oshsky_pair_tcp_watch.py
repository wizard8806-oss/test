"""Bounded, passive Windows TCP observations for the two known local V4 pairs.

No sockets, packets, process handles, configuration or log reads. Retain only
the two loopback pairs in memory. Output contains no ports, PIDs or addresses.
"""
import csv
import ctypes
from datetime import datetime
from functools import lru_cache
import os
from pathlib import Path
import shutil
import struct
import sys
import time


START = datetime(2026, 12, 29, 8)
END = datetime(2026, 12, 29, 22)
DAY = "Oshsky-Pair-Pump2-29D"
FOLDER = "Oshsky-Pair-TCP-29D"
PORTS = (50008, 50007)  # fixed pair from the V4 profile, IPv4 only
LOCAL = b"\x7f\x00\x00\x01"
ENTRY = struct.Struct("<I4s4s4s4sI")  # MIB_TCPROW_OWNER_PID
STATES = ("?", "CLOSED", "LISTEN", "SYN_SENT", "SYN_RCVD", "ESTABLISHED",
          "FIN_WAIT1", "FIN_WAIT2", "CLOSE_WAIT", "CLOSING", "LAST_ACK",
          "TIME_WAIT", "DELETE")
HEADER = ["wall_ms", "read_ms"] + [
    name + "_" + field for name in ("kut", "bench")
    for field in ("state", "client", "gateway", "tw", "generation")]


def pairs(raw):
    """Group the two sides by their common ephemeral port. Discard other rows."""
    if len(raw) < 4:
        raise ValueError("short table")
    size, = struct.unpack_from("<I", raw)
    if 4 + size * ENTRY.size > len(raw):
        raise ValueError("incomplete table")
    targets = {p: {} for p in PORTS}
    for i in range(size):
        state, local, src, remote, dest, owner = ENTRY.unpack_from(raw, 4 + i * ENTRY.size)
        if local != LOCAL or remote != LOCAL or state == 2:
            continue
        src = int.from_bytes(src[:2], "big")
        dest = int.from_bytes(dest[:2], "big")
        if (src in PORTS) == (dest in PORTS):
            continue
        port, endpoint, side = (src, dest, 1) if src in PORTS else (dest, src, 0)
        group = targets[port].setdefault(endpoint, [None, None])
        if group[side] is not None or not 1 <= state < len(STATES):
            raise ValueError("ambiguous row")
        group[side] = (state, owner)
    return targets


@lru_cache(maxsize=1)
def tcp_reader():
    from ctypes import wintypes as w
    read = ctypes.WinDLL("iphlpapi.dll", winmode=0x800).GetExtendedTcpTable
    read.argtypes = [ctypes.c_void_p, ctypes.POINTER(w.DWORD), w.BOOL,
                     w.ULONG, ctypes.c_int, w.ULONG]
    read.restype = w.DWORD
    return read


def snapshot():
    # AF_INET, TCP_TABLE_OWNER_PID_CONNECTIONS. Never persist the OS table.
    read = tcp_reader()
    size = ctypes.c_ulong(65536)
    for _ in range(2):
        if not 4 <= size.value <= 1024 * 1024:
            raise ValueError("table limit")
        buf = ctypes.create_string_buffer(size.value)
        result = read(buf, ctypes.byref(size), False, 2, 4, 0)
        if result == 0:
            return pairs(buf.raw[:size.value])
        if result != 122:  # ERROR_INSUFFICIENT_BUFFER
            raise OSError("TCP table unavailable")
    raise OSError("TCP table changed")


def active(groups):
    return [(port, sides) for port, sides in groups.items()
            if any(row and row[0] not in (1, 11, 12) for row in sides)]


class Watch:
    def __init__(self, initial):
        # Start with one confirmed pair per station and the same two processes.
        baseline = []
        for p in PORTS:
            rows = active(initial[p])
            if len(rows) != 1 or not all(v and v[0] == 5 and v[1] for v in rows[0][1]):
                raise ValueError("need two established pairs")
            baseline.append(tuple(v[1] for v in rows[0][1]))
        if baseline[0] != baseline[1] or baseline[0][0] == baseline[0][1]:
            raise ValueError("unexpected owners")
        self.owners = baseline[0]
        self.previous = {p: None for p in PORTS}
        self.number = {p: 0 for p in PORTS}

    def describe(self, p, groups):
        rows = active(groups)
        tw = sum(any(v and v[0] == 11 for v in sides) for sides in groups.values())
        if len(rows) != 1:
            self.previous[p] = None
            return ("MULTIPLE" if rows else "NONE", "-", "-", tw, 0)
        port, sides = rows[0]
        names = [STATES[v[0]] if v else "-" for v in sides]
        if any(v and v[0] not in (1, 11, 12) and v[1] != expected
               for v, expected in zip(sides, self.owners)):
            state = "OWNER_CHANGED"
        elif all(v and v[0] == 5 for v in sides):
            state = "PAIR"
        else:
            state = "TRANSITION"
        if state == "PAIR" and self.previous[p] != port:
            self.number[p] += 1
        self.previous[p] = port if state == "PAIR" else None
        return (state, *names, tw, self.number[p] if state == "PAIR" else 0)

    def sample(self, table):
        return [v for p in PORTS for v in self.describe(p, table[p])]


def run(base, record, *, night=None):
    begin, end = (night.start, night.end) if night else (START, END)
    day = base / (night.day if night else DAY)
    target = base / (night.tcp if night else FOLDER)
    now = datetime.now()
    if not begin <= now < end or not day.is_dir() or (day / "STOP").exists():
        raise SystemExit("Запись не найдена или её срок вышел")
    deadline = time.monotonic() + (end - now).total_seconds()
    table = snapshot()
    watch = Watch(table)
    if not record:
        print(*watch.sample(table))
        return
    if shutil.disk_usage(base).free < 256 * 1024 * 1024:
        raise SystemExit("Мало места")
    target.mkdir()  # single writer, no replacement or appending to previous data
    with (target / "Pairs.csv").open("x", encoding="utf-8-sig", newline="") as output:
        writer = csv.writer(output, delimiter=";")
        writer.writerow(HEADER)
        while time.monotonic() < deadline and datetime.now() < end:
            if (day / "STOP").exists() or (target / "STOP").exists():
                break
            start = time.monotonic()
            wall = datetime.now()
            row = watch.sample(snapshot())
            cost = round(1000 * (time.monotonic() - start))
            writer.writerow([wall.isoformat(" ", timespec="milliseconds"), cost, *row])
            output.flush()
            if output.tell() >= 12 * 1024 * 1024 or cost > 1000:
                break
            time.sleep(max(0, min(start + 1, deadline) - time.monotonic()))


if __name__ == "__main__":
    if os.name != "nt" or sys.argv[1:] not in (["--sample"], ["--until-22-29"]):
        raise SystemExit("Windows, только --sample или --until-22-29")
    run(Path(__file__).parent, sys.argv[1] == "--until-22-29")

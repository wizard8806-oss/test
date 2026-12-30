"""Two synthetic FC03 slaves for an offline guest. No upstream, writes or clock changes."""
import argparse
import csv
from datetime import datetime, timedelta
from pathlib import Path
from select import select
import socket
import struct
import sys
import time

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "oshsky_gateway_lab"

from .drain_trials import framed, response
from .native_cycle import GROUPS, QUERIES, isolation
from .pump2_cycle import REPLY_MS
from .pump2_pipes import require

PORTS = {"A": 46170, "B": 46171}
SINGLE = framed(struct.pack(">BBHH", 1, 3, 2840, 1))
# To *expire* a 5 s timer at -2.197 s, omit a reply starting at -7.197 s.
DROP_AT = -7197
POST_MS = 60_000


def boundary(start, mode):
    tomorrow = datetime.combine(start.date() + timedelta(days=1), datetime.min.time())
    if mode == "midnight":
        require(45 <= (tomorrow - start).total_seconds() <= 900,
                "start between 23:45:00 and 23:59:15 guest local time")
        return tomorrow
    require(mode == "day" and start + timedelta(seconds=106) < tomorrow,
            "day control must stay on the same date")
    return start + timedelta(seconds=45)


class Lane:
    """Independent per-port state. A deliberate missing reply never queues up later."""
    def __init__(self, name, tags, fault, log):
        require(name in PORTS and tags in (32, 62), "bad profile")
        self.name, self.log = name, log
        self.single = name == "A" and tags == 32
        self.queries = (SINGLE,) if self.single else QUERIES
        self.inject = name == "A" and fault
        self.dropped = False
        self.counter = 0
        self.client = None
        self.reset()

    def reset(self):
        self.index = 0
        self.buf = bytearray()
        self.due = None
        self.silent = False

    def close(self):
        if self.client is not None:
            self.client.close()
            self.client = None
        self.reset()

    def receive(self, chunk, ms):
        require(self.due is None and not self.silent, "overlap or retry on silent channel")
        self.buf.extend(chunk)
        # Compare the exact request, including unit, function, start, count and CRC.
        expected = self.queries[self.index]
        require(chunk and expected.startswith(self.buf), "unexpected frame or order")
        if self.buf != expected:
            return
        self.buf.clear()
        self.log(ms, self.name, "read", self.index + 1)
        if self.inject and not self.dropped and DROP_AT <= ms < -5000:
            self.dropped = self.silent = True
            self.log(ms, self.name, "omit", self.index + 1)
            return
        self.due = ms + REPLY_MS[12 if self.single else self.index]

    def emit(self, ms, send):
        if self.due is None or ms < self.due:
            return
        start, size = (2840, 1) if self.single else GROUPS[self.index]
        if start == 2840:
            self.counter = (self.counter + 1) % 65536
        send(response(5 + size * 2, self.counter))
        self.log(ms, self.name, "sent", self.index + 1, self.counter if start == 2840 else "")
        self.index = (self.index + 1) % len(self.queries)
        self.due = None


def observations(events, name, tags):
    """Summarize only what the isolated peer observed. Never infer OPC tag quality."""
    rows = [(ms, event, pos, value) for ms, lane, event, pos, value in events if lane == name]
    last = 1 if tags == 32 and name == "A" else len(QUERIES)
    starts = [ms for ms, kind, pos, _ in rows if kind == "read" and pos == 1]
    ends = [ms for ms, kind, pos, _ in rows if kind == "sent" and pos == last]
    before = [ms for ms in ends if ms < 0]
    after = [ms for ms in starts if ms >= 0]
    markers = [(ms, v) for ms, kind, _, v in rows if kind == "sent" and v != ""]
    gaps = [b[0] - a[0] for a, b in zip(markers, markers[1:])]
    full_after = [ms for ms in ends if after and ms >= after[0]]
    return dict(cycles_before=len(before), cycles_after=len(full_after),
                first_new_cycle_ms=after[0] if after else None,
                marker_gap_max_ms=max(gaps, default=None),
                last_marker_ms=markers[-1][0] if markers else None)


def serve(tags, mode, fault, writer):
    isolation()
    start = datetime.now()
    then = time.monotonic_ns()
    edge = boundary(start, mode)
    offset = round((edge - start).total_seconds() * 1000)
    writer.writerow(("guest_local", "relative_ms", "branch", "event", "position", "marker"))

    events = []

    def log(ms, name, event, position="", marker=""):
        events.append((ms, name, event, position, marker))
        stamp = (edge + timedelta(milliseconds=ms)).isoformat(timespec="milliseconds")
        writer.writerow((stamp, ms, name, event, position, marker))
        if event not in ("read", "sent"):
            print(stamp, name, event, flush=True)

    lanes = [Lane(name, tags, fault, log) for name in PORTS]
    listeners = {}
    try:
        for lane in lanes:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listeners[sock] = lane
            if sys.platform == "win32":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("127.0.0.1", PORTS[lane.name]))
            sock.listen(1)
        print("READY", tags, mode, "timeout" if fault else "normal", edge.isoformat(), flush=True)
        log(-offset, "-", "ready")
        next_check = -offset
        crossed = False
        while True:
            ms = (time.monotonic_ns() - then) // 1_000_000 - offset
            if ms >= next_check:
                isolation()
                drift = (datetime.now() - edge).total_seconds() * 1000 - ms
                require(abs(drift) < 250, "clock discontinuity")
                next_check = ms + 1000
            if not crossed and ms >= 0:
                log(ms, "-", "boundary")
                crossed = True
            if ms >= POST_MS:
                break
            clients = {l.client: l for l in lanes if l.client is not None}
            due = min([ms + 100, POST_MS] + [l.due for l in lanes if l.due is not None])
            ready, _, _ = select([*clients, *listeners], [], [], max(due-ms, 0)/1000)
            ms = (time.monotonic_ns() - then) // 1_000_000 - offset
            for sock in ready:
                if sock in listeners:
                    lane = listeners[sock]
                    peer, addr = sock.accept()
                    if lane.client is not None or addr[0] != "127.0.0.1":
                        peer.close()
                        raise RuntimeError("unexpected client")
                    peer.settimeout(0.5)
                    lane.client = peer
                    log(ms, lane.name, "connect")
                else:
                    lane = clients[sock]
                    try:
                        data = sock.recv(9)
                    except ConnectionResetError:
                        data = b""
                    if not data:
                        log(ms, lane.name, "disconnect")
                        lane.close()
                    else:
                        lane.receive(data, ms)
            for lane in lanes:
                if lane.client is not None:
                    lane.emit(ms, lane.client.sendall)
        log(ms, "-", "end")
        for name in PORTS:
            summary = observations(events, name, tags)
            print(name, summary)
            if not summary["cycles_before"] or summary["cycles_after"] < 2:
                print("CHECK", name, "insufficient cycles before or after the boundary")
        require(not fault or lanes[0].dropped, "no A read in injection window")
    finally:
        for lane in lanes:
            lane.close()
        for sock in listeners:
            sock.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tags", type=int, choices=(32, 62))
    parser.add_argument("mode", choices=("day", "midnight"))
    parser.add_argument("scenario", choices=("normal", "timeout"))
    args = parser.parse_args()
    isolation()
    dest = Path.home() / f"Twin{args.tags}-{args.mode}-{args.scenario}-{datetime.now():%Y%m%d-%H%M%S}.csv"
    with dest.open("x", encoding="ascii", newline="", buffering=1) as output:
        serve(args.tags, args.mode, args.scenario == "timeout", csv.writer(output))
    print("Capture ended. Check both logs and counters before judging the run.")


if __name__ == "__main__":
    main()

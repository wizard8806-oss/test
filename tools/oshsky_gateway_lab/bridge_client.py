"""One dual TCP experiment with BridgeReplay, only in a private Linux lab."""
import hashlib
from pathlib import Path
import select
import socket
import struct
import subprocess
import sys

if __name__ == "__main__" and not __package__:
    path = Path(__file__).resolve().parent
    sys.path.insert(0, str(path.parent))
    __package__ = path.name

from .bridge import exchange, exchange_adaptive, exchange_after_zero
from .association import SIZES
from .combined_client import GATEWAY, now, require
from .drain_client import Link, pause
from .drain_trials import framed, request


def answer(size, marker):
    words = (size - 5) // 2
    return framed(bytes((1, 3, words * 2)) + struct.pack(">" + "H"*words, *range(marker, marker+words)))


class Upstream(Link):
    sent_at = None

    def sendall(self, data):
        self.sock.sendall(data)
        self.sent_at = now()


class Pair:
    """No simultaneous clients. The bridge knows neither marker nor fault."""
    now = staticmethod(now)

    def __init__(self, downstream, upstream, cancel, finish=None):
        self.client = downstream
        self.peer = upstream
        self.cancel = cancel
        self.finish = finish
        self.observed = bytearray()

    def event(self, until):
        deadline = until
        if self.finish and self.peer.sent_at is not None:
            deadline = min(until, self.peer.sent_at + self.finish[0])
        ready, _, _ = select.select([self.client, self.peer.sock], [], [], max(0, deadline-now())/1000)
        if self.finish and self.peer.sent_at is not None and now() >= self.peer.sent_at + self.finish[0]:
            self.finish[1].shutdown(socket.SHUT_WR)
            self.finish = None
            return self.event(until)
        if self.client in ready:
            try:
                return "client", self.client.recv(9)
            except ConnectionResetError:
                return "client", b""
        if self.peer.sock in ready:
            count = self.cancel[0] if self.cancel else 257
            data = self.peer.sock.recv(count)
            self.observed.extend(data)
            if self.cancel:
                # Force the simulated client to vanish after the prefix,
                # without first delivering a partial reply to it.
                self.cancel[1].setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                self.cancel[1].close()
                self.cancel = None
            return "peer", data
        return "tick", None

    def deliver(self, frame):
        self.client.sendall(frame)


def receive(sock):
    data = bytearray()
    while True:
        block = sock.recv(257)
        if not block:
            return bytes(data)
        data.extend(block)
        require(len(data) <= 257, "excess output")


def turn(size, history, previous=None, abort=False, finish_ms=None, expected_input=None,
         route=exchange):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(2)
        with socket.create_connection(listener.getsockname(), timeout=2) as caller:
            with listener.accept()[0] as downstream:
                downstream.settimeout(2)
                listener.close()
                caller.sendall(request(size))
                upstream = Upstream()
                try:
                    cancel = (2 if size == 7 else 1, caller) if abort else None
                    finish = (finish_ms, caller) if finish_ms else None
                    pair = Pair(downstream, upstream, cancel, finish)
                    result = route(pair, size, history=history, previous=previous)
                finally:
                    upstream.close()
            frame = b"" if abort else receive(caller)
            if expected_input is not None:
                require(pair.observed == expected_input, "different input bytes")
            require(result.recovery.closed.reason == "eof", "incomplete cleanup")
            require((result.status == "accepted") == bool(frame), "delivery discrepancy")
            require(not frame or frame == answer(size, 3000 if previous is None else 3200),
                    "stale or corrupt delivery")
            return result


def bare(size, batch, control, delay):
    # Same synthetic prefix. No independent upstream owner in this control.
    original = Link()
    n = 2 if size == 7 else 1
    try:
        original.sock.sendall(request(size))
        require(len(original.sock.recv(n, socket.MSG_WAITALL)) == n, "prefix")
        pending = len(original.sock.recv(257, socket.MSG_PEEK))
        require(pending == batch - n, "unexpected remainder")
    finally:
        original.close()
    at = now()
    print("closed", file=control, flush=True)
    pause(at + delay)
    attempt = now() - at
    link = Link()
    try:
        try:
            link.sock.sendall(request(27))
            data = receive_exact(link.sock, 27)
        except (BrokenPipeError, ConnectionResetError):
            data = b""
        require(not data or data == answer(27, 3200), "control data")
        return ("bare", n, 0, -1, attempt, "accepted" if data else "refused"), len(data)
    finally:
        link.close()


def receive_exact(sock, size):
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            break
        data.extend(chunk)
    return bytes(data)


def trial(control, fault, size, follow, delay, gap=0, route=exchange):
    if follow == "direct":
        require(fault in ("abort", "drop"), "no direct control")
        return bare(size, size + (1 if fault == "drop" else -1), control, delay)
    started = now()
    # A pristine synthetic line is known only in this new namespace.
    finish = gap if fault == "elapsed" and gap != 5000 else None
    history = SIZES if fault in ("old", "repeat") or follow == "history" else ()
    first = turn(size, history,
                 abort=fault in ("abort", "drop"), finish_ms=finish, route=route)
    end = first.recovery.closed
    print("closed", file=control, flush=True)
    if follow in ("none", "history"):
        attempt, status, second_bytes = -1, "-", "-"
    else:
        pause(end.closed_ms + delay)
        attempt = now() - end.closed_ms
        expected = None
        if fault in ("twinOld", "twinNew"):
            late = gap > 500 and route is not exchange_after_zero
            expected = (b"\x00" if gap else b"") + (b"" if late else answer(size, 3200))
        second_size = size if follow in ("same", "late39", "both39", "clean39") else 27
        second = turn(second_size, SIZES, first, expected_input=expected, route=route)
        status, second_bytes = second.status, second.received
        if expected is not None:
            require(status == ("incomplete" if late else "ambiguous") and
                    second_bytes == len(expected), "twin guard")
        if fault in ("silent", "elapsed", "twinOld", "twinNew"):
            require(first.status == ("cancelled" if finish else "timeout") and
                    not first.received, "first exchange")
    return (first.status, first.received, end.discarded, end.closed_ms-started, attempt, status), second_bytes


def run(fault, size, gap, follow, delay, route=exchange):
    require(socket.if_nameindex() == [(1, "lo")], "isolated loopback required")
    require(hashlib.sha256(Path("Gateway291.jar").read_bytes()).hexdigest() == GATEWAY,
            "wrong Gateway component")
    require(delay in (3000, 10000), "delay")
    if fault in ("twinOld", "twinNew"):
        require(follow == "same" and (size, gap) in
                ((23, 0), (37, 0), (39, 0), (57, 73), (7, 67), (9, 945), (9, 1214)), "twins")
    if fault in ("burst", "burstTail"):
        require((size == 57 and gap == 73 and fault == "burst" or size == 7 and gap == 67)
                and follow in ("none", "history") and delay == 3000, "burst fixture")
    if fault == "elapsed":
        require(size == 39 and gap in (3300, 3522, 5000) and
                follow in ("late39", "both39", "clean39", "control27", "clean27"), "elapsed fixture")
    if fault == "silent":
        require(size == 39 and gap == 0 and
                (follow in ("late39", "late27") or
                 (delay, follow) in ((3000, "clean39"), (10000, "control27"))), "late fixture")
    log_path = Path("logs/gateway.log")
    offset = log_path.stat().st_size if log_path.exists() else 0
    args = ["java", "-Xmx128m", "-XX:ActiveProcessorCount=2", "-Djava.awt.headless=true",
            "-Duser.home=/lab", "-Djava.net.preferIPv4Stack=true", "-cp", ".:Gateway291.jar",
            "BridgeReplay", fault, str(size), str(gap), follow]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True) as proc:
        try:
            require(any(line.strip() == "READY" for line in proc.stdout), "startup")
            result, second_bytes = trial(proc.stdin, fault, size, follow, delay, gap, route)
            log = proc.communicate("done\n", timeout=15)[0]
            require(proc.returncode == 0 and "DONE" in log.splitlines(), "peer verification")
            forwarded = "FORWARDED" in log.splitlines()
            require(forwarded == (result[-1] not in ("refused", "early traffic", "-")), "forward mismatch")
            if result[-1] in ("refused", "early traffic"):
                require("NOT_FORWARDED" in log.splitlines(), "undetermined refusal")
            with log_path.open("rb") as local:
                local.seek(offset)
                busy = local.read().count(b"Client already connected")
            require(busy == int(result[-1] == "refused"), "busy count")
        finally:
            if proc.poll() is None:
                proc.terminate()
    timing = []
    if fault == "elapsed":
        times = [s.split()[1:] for s in log.splitlines() if s.startswith("TIMING ")]
        require(len(times) == 1 and len(times[0]) == 3, "missing timing")
        timing = list(map(int, times[0]))
        closed, injected, tx = timing
        require(0 < closed < 6622 and (tx > 0) == forwarded, "timing mismatch")
        require(injected == -1 if follow.startswith("clean") else 6622 <= injected < 6650,
                "injection outside window")
        if follow == "clean27":
            require(result[-1] == "accepted" and second_bytes == 27, "missing fresh control")
    print(fault, size, gap, follow, delay, *result, int(forwarded), second_bytes, *timing, sep=",")


if __name__ == "__main__":
    modes = {"--adaptive": exchange_adaptive, "--after-zero": exchange_after_zero}
    if len(sys.argv) != 6 and not (len(sys.argv) == 7 and sys.argv[6] in modes):
        sys.exit("bridge_client.py fault size gap follow delay [--adaptive|--after-zero]")
    run(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], int(sys.argv[5]),
        modes[sys.argv[6]] if len(sys.argv) == 7 else exchange)

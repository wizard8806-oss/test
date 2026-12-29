"""One synthetic read on two TCP pairs in a loopback-only Linux lab."""
import hashlib
from pathlib import Path
import socket
import subprocess
import sys
import time

if __name__ == "__main__" and not __package__:
    path = Path(__file__).resolve().parent
    sys.path.insert(0, str(path.parent))
    __package__ = path.name

from .bridge import exchange, exchange_adaptive, exchange_after_zero
from .bridge_client import Pair, Upstream, answer, receive, request
from .combined_client import GATEWAY, require
from .zero_stream import valid_crc


CASES = ((9,207), (57,253), (15,99), (17,177), (9,1214))
ALL_CASES = CASES + ((9,945), (9,1650))
MODES = {None: exchange, 500: exchange_adaptive, 1500: exchange_after_zero}


class TimedPair(Pair):
    def __init__(self, client, peer):
        super().__init__(client, peer, None)
        self.first = None
        self.last = None
        self.delivery = None

    def event(self, until):
        side, chunk = super().event(until)
        if side == "peer" and chunk:
            self.last = time.monotonic_ns()
            if self.first is None:
                self.first = self.last
        return side, chunk

    def deliver(self, frame):
        require(self.delivery is None and self.last is not None, "unexpected delivery")
        self.delivery = time.monotonic_ns()
        require(self.delivery - self.last >= 500_000_000, "hold shortened")
        require(self.peer.sock.fileno() == -1, "upstream not closed")
        super().deliver(frame)


def trial(size, fault, gap, history, limit=None):
    query = request(size)
    expected = answer(size, 3000)
    require(valid_crc(query) and valid_crc(expected), "fixture CRC")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(2)
        with socket.create_connection(listener.getsockname(), timeout=2) as caller:
            with listener.accept()[0] as client:
                listener.close()
                client.settimeout(2)
                start = time.monotonic_ns()
                caller.sendall(query)
                upstream = Upstream()
                try:
                    pair = TimedPair(client, upstream)
                    outcome = MODES[limit](pair, size, history=history)
                finally:
                    upstream.close()
            out = receive(caller)
            elapsed = (time.monotonic_ns() - start) / 1e6

    require(outcome.recovery.closed.reason == "eof", "cleanup")
    if fault == "twoZeros":
        require(pair.observed == bytes(2), "wrong prefix")
        target = "unit"
    elif gap > (limit or 500):
        require(pair.observed == bytes(1), "late response consumed")
        target = "incomplete"
    else:
        data = bytearray(expected)
        if fault == "badcrc":
            data[-1] ^= 1
        require(pair.observed == bytes(1) + data, "upstream data mismatch")
        target = "CRC" if fault == "badcrc" else "ambiguous" if history else "accepted"
    require(outcome.status == target, "unexpected verdict " + outcome.status)
    require(out == (expected if target == "accepted" else b""), "output mismatch")
    require(not out or valid_crc(out), "output CRC")
    observed_ms = (pair.last - pair.first) / 1e6 if len(pair.observed) > 2 else None
    require(bool(out) == (pair.delivery is not None), "delivery discrepancy")
    counts = (len(pair.observed), observed_ms, outcome.status, len(out), round(elapsed, 3))
    if limit is None:
        return counts
    held = round((pair.delivery - pair.last) / 1e6, 3) if pair.delivery else None
    return (*counts, held)


def run(index, fault, old, limit=None):
    require(limit in MODES, "limit")
    require(socket.if_nameindex() == [(1, "lo")], "loopback only")
    require(hashlib.sha256(Path("Gateway291.jar").read_bytes()).hexdigest() == GATEWAY, "JAR")
    cases = CASES if limit is None else ALL_CASES
    require(0 <= index < len(cases) and fault in ("zero", "badcrc", "twoZeros"), "fixture")
    size, gap = cases[index]
    args = ["java", "-Xmx128m", "-XX:ActiveProcessorCount=2", "-Djava.awt.headless=true",
            "-Duser.home=/lab", "-Djava.net.preferIPv4Stack=true", "-cp", ".:Gateway291.jar",
            "CrcReplay", fault, str(index)]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True) as p:
        try:
            require(any(line.strip() == "READY" for line in p.stdout), "startup")
            counts = trial(size, fault, gap, (size,) if old else (), limit)
            stdout = p.communicate("done\n", timeout=5)[0]
            require(p.returncode == 0 and "DONE" in stdout.splitlines(), "peer")
            injected, = [int(s.split()[1]) for s in stdout.splitlines() if s.startswith("EMITTED ")]
            require(injected >= gap, "early injection")
        finally:
            if p.poll() is None:
                p.terminate()
    prefix = () if limit is None else (limit,)
    print(*prefix, index, fault, int(old), size, gap, injected, *counts, sep=",", flush=True)


if __name__ == "__main__":
    header = "case,fault,old,size,gap_ms,emitted_ms,received_bytes,observed_ms,status,delivered_bytes,client_ms"
    if sys.argv[1:] == ["--after-zero"]:
        print("limit_ms," + header + ",held_ms")
        for n in (5, 4, 6, 3):
            run(n, "zero", False, 500)
            run(n, "zero", False, 1500)
        for n in (5, 4):
            run(n, "badcrc", False, 1500)
            run(n, "zero", True, 1500)
        run(5, "twoZeros", False, 1500)
        sys.exit(0)
    if sys.argv[1:]:
        sys.exit("crc_client.py [--after-zero]")
    print(header)
    for n in range(len(CASES)):
        run(n, "zero", False)
    for n in range(4):
        run(n, "badcrc", False)
    run(2, "twoZeros", False)
    run(3, "zero", True)

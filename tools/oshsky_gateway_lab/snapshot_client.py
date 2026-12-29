"""Isolated synthetic timing trial. Observe only. No route to an OPC tag."""
import hashlib
from pathlib import Path
import socket
import subprocess
import sys

if __name__ == "__main__" and not __package__:
    path = Path(__file__).resolve().parent
    sys.path.insert(0, str(path.parent))
    __package__ = path.name

from .combined_client import GATEWAY, now, require
from .drain import QUIET_MS, discard
from .drain_client import Link, pause
from .drain_trials import request
from .snapshot import Image, SIZE, assess, decode, encode
from .zero_stream import ReadStream


def observe(link):
    stream = ReadStream()
    sent = now()
    link.sock.sendall(stream.request(request(SIZE), sent))
    wire = bytearray()
    while True:
        chunk = link.read_until(257, sent + 5000)
        wire.extend(chunk)
        if stream.reply(chunk, now()) is not None:
            return bytes(wire), stream


def close(link, stream):
    outcome = discard(stream, link, now)
    require(outcome.reason == "eof" and not outcome.discarded, "unconfirmed close")
    return outcome.closed_ms


def trial(delay):
    link = Link()
    try:
        initial, _ = observe(link)
        base = decode(initial)
        require(base == Image(40, 5, 1, 232, 1, 0, 287, 2, 0), "reference")
        stream = ReadStream()
        start = now()
        link.sock.sendall(stream.request(request(SIZE), start))
        try:
            link.read_until(257, start + 5000)
        except TimeoutError:
            require(now() >= start + 5000, "early timeout")
        else:
            raise ValueError("expected silence")
        closed = close(link, stream)
    finally:
        link.close()
    pause(closed + delay)
    attempt = now() - closed
    link = Link()
    try:
        pause(now() + QUIET_MS)
        wire, stream = observe(link)
        close(link, stream)
        return attempt, base, wire, assess(wire, base)
    finally:
        link.close()


def run(origin, delay, gap):
    require(socket.if_nameindex() == [(1, "lo")], "isolated loopback required")
    require(hashlib.sha256(Path("Gateway291.jar").read_bytes()).hexdigest() == GATEWAY,
            "wrong Gateway component")
    require(origin in ("old", "new") and delay in (3000, 10000) and gap in (0, 67), "scenario")
    args = ["java", "-Xmx128m", "-XX:ActiveProcessorCount=2", "-Djava.awt.headless=true",
            "-Duser.home=/lab", "-Djava.net.preferIPv4Stack=true", "-cp", ".:Gateway291.jar",
            "SnapshotReplay", origin, str(gap)]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True) as proc:
        try:
            require(any(line.strip() == "READY" for line in proc.stdout), "startup")
            attempt, base, wire, status = trial(delay)
            log = proc.communicate("X", timeout=5)[0]
            require(proc.returncode == 0 and "DONE" in log.splitlines(), "source")
        finally:
            if proc.poll() is None:
                proc.terminate()
    expected = base.publish(pressure=(1, 232, 1), drive=(287, 2))
    require(wire == (bytes(1) if gap else b"") + encode(expected.words()), "unexpected reply")
    require(attempt >= delay and status == "advanced", "counter comparison")
    print(origin, delay, gap, attempt, len(wire), base.version, decode(wire).version, status, sep=",")


if __name__ == "__main__":
    run(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]))

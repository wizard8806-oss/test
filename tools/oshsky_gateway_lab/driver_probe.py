"""Control for the offline Java NativeWindow listener. The client is synthetic.

Only a fixed loopback fixture with an in-memory peer. No MasterOPC installation,
endpoint selection, physical devices, production use, or changes to the profile.
"""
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

from .bridge_client import answer, receive_exact
from .combined_client import GATEWAY, PAUSE_MS, now, require
from .drain import Recovery, QUIET_MS
from .drain_client import Link, pause
from .drain_trials import framed
from .zero_stream import ReadStream

# Independent list of the 18 groups, checked against both profiles in tests.
GROUPS = ((720, 4), (2100, 26), (2132, 20), (2180, 26), (2206, 2), (2300, 9),
          (2329, 1), (2360, 1), (2498, 16), (2550, 5), (2669, 1), (2800, 26),
          (2840, 17), (2884, 2), (3120, 6), (3610, 18), (3640, 10), (3780, 20))


def query(index):
    return framed(struct.pack(">BBHH", 1, 3, *GROUPS[index]))


def size(index):
    return GROUPS[index][1] * 2 + 5


def control(sock, index, marker):
    sock.sendall(query(index))
    expected = answer(size(index), marker)
    require(receive_exact(sock, len(expected)) == expected, "unexpected marker")


def trial(kind, mode, wait, cancel_ms):
    old = Link()
    recovery = None
    pending = 0
    try:
        for step in range(23):
            if step == 18:
                pause(now() + PAUSE_MS)
            control(old.sock, step % 18, 1000 + step)
        if kind == "clean":
            control(old.sock, 5, 2000)
            old.finish_sending()
            require(old.sock.recv(1) == b"", "no EOF")
        else:
            stream = ReadStream()
            old.sock.sendall(stream.request(query(5), now()))
            first = old.sock.recv(1)
            require(first == b"\x00" and stream.reply(first, now()) is None, "first byte")
            pause(now() + cancel_ms)
            if select.select([old.sock], [], [], 0)[0]:
                pending = len(old.sock.recv(257, socket.MSG_PEEK))
            require(pending == (21 if kind == "short" else 23 if cancel_ms else 0),
                    "unread suffix")
            # Imitate a cancelled client, never infer a cancellation from 00.
            if mode == "drain":
                recovery = Recovery(stream, old, now)
                require(recovery.closed.reason == "eof" and recovery.closed.discarded == pending,
                        "incomplete close")
    finally:
        old.close()
    closed = now()
    pause(closed + wait)
    new = Link()
    try:
        connected = now()
        if recovery:
            recovery.connected(connected)
            pause(connected + QUIET_MS)
            check = recovery.first(query(0), now(), possible_old={size(i) for i in range(18)})
        sent = now()
        try:
            new.sock.sendall(query(0))
            data = receive_exact(new.sock, size(0))
        except (ConnectionResetError, BrokenPipeError):
            data = b""
        took = now() - closed
        verdict = "-"
        if data:
            require(data == answer(size(0), 3100), "control mismatch")
            if recovery:
                check.advance(now(), data)
                require(check.state == "holding", "unexpected reply")
                # Do not forward anything. Check independently of the scorer.
                try:
                    extra = new.read_until(257, check.deadline + 1)
                except TimeoutError:
                    extra = None
                check.advance(now(), extra)
                verdict = check.state
                require(verdict == "ambiguous" and check.result is None, "same size not blocked")
            control(new.sock, 1, 3200)
        return (pending, recovery.closed.discarded if recovery else "-", connected - closed,
                sent - closed, took if data else "-", int(bool(data)), verdict)
    finally:
        new.close()


def run(kind, mode, wait, cancel_ms):
    require(socket.if_nameindex() == [(1, "lo")], "isolated loopback required")
    require(cancel_ms == 0 or (kind == "split" and cancel_ms == 400), "cancel time")
    require(kind in ("short", "split", "clean") and mode in ("direct", "drain")
            and wait in (3000, 10000) and (kind != "clean" or mode == "direct"), "fixture")
    require(hashlib.sha256(Path("Gateway291.jar").read_bytes()).hexdigest() == GATEWAY, "lab JAR")
    args = ["java", "-Xmx128m", "-XX:ActiveProcessorCount=2", "-Djava.awt.headless=true",
            "-Duser.home=/lab", "-Djava.net.preferIPv4Stack=true", "-cp", ".:Gateway291.jar",
            "NativeWindow", "listen", kind, "6", "265" if kind == "split" else "0"]
    local = Path("logs/gateway.log")
    offset = local.stat().st_size if local.exists() else 0
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as proc:
        try:
            require(any(line.strip() == "READY listen" for line in proc.stdout), "startup")
            result = trial(kind, mode, wait, cancel_ms)
            log = proc.communicate(timeout=38)[0]
            require(proc.returncode == 0 and log.count(" baseline bytes=") == 23, "baseline")
            count = log.count("NEXT position=")
            require(count == 2*result[-2] and ("NO_FORWARD_WITHIN_35S" in log) == (not count),
                    "control forwarding")
            with local.open("rb") as f:
                f.seek(offset)
                busy = f.read().count(b"Client already connected")
            require(busy == int(not count), "busy")
            print(kind, mode, wait, cancel_ms, *result, count, busy, sep=",")
        finally:
            if proc.poll() is None:
                proc.terminate()


if __name__ == "__main__":
    run(sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))

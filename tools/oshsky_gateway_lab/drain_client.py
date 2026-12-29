"""Test client for DrainReplay in a private, loopback-only Linux lab.

The Java fixture alone knows which replies it will send. Timing and the
conservative policy see the same wire bytes. Only the scorer reads markers.
"""
import hashlib
from pathlib import Path
import socket
import struct
import subprocess
import sys
import time

if __name__ == "__main__" and not __package__:
    path = Path(__file__).resolve().parent
    sys.path.insert(0, str(path.parent))
    __package__ = path.name

from .combined_client import GATEWAY, SIZES, now, query, require
from .drain import FirstReply, QUIET_MS, RECONNECT_MS, Recovery, discard
from .zero_stream import ReadStream


class Link:
    def __init__(self):
        require(socket.if_nameindex() == [(1, "lo")], "isolated loopback required")
        self.sock = socket.create_connection(("127.0.0.1", 46020), timeout=2)

    def finish_sending(self):
        self.sock.shutdown(socket.SHUT_WR)

    def read_until(self, count, deadline):
        remaining = deadline - now()
        if remaining <= 0:
            raise TimeoutError
        self.sock.settimeout(remaining / 1000)
        return self.sock.recv(count)

    def close(self):
        self.sock.close()


def pause(until):
    while now() < until:
        time.sleep(max(0, until - now()) / 1000)


def trial(control, position, history):
    old = Link()
    stream = ReadStream()
    try:
        old.sock.sendall(stream.request(query(position), now()))
        prefix = old.read_until(1, now() + 2000)
        require(prefix == bytes(1) and stream.reply(prefix, now()) is None, "first byte")
        # Only this explicit simulator cancellation triggers cleanup. A leading
        # zero alone is valid while the original request remains active.
        cancelled = now()
        recovery = Recovery(stream, old, now)
    finally:
        old.close()
    end = recovery.closed
    require(end.reason == "eof" and end.discarded == SIZES[position - 1], "drain not confirmed")
    print("closed", file=control, flush=True)
    pause(end.closed_ms + RECONNECT_MS)
    new = Link()
    try:
        up = now()
        recovery.connected(up)
        ignored = 0
        while now() < up + QUIET_MS:
            try:
                block = new.read_until(257, up + QUIET_MS)
            except TimeoutError:
                continue
            require(bool(block), "closed before request")
            ignored += len(block)
            require(ignored <= 512, "pre-request traffic limit")
        sent = now()
        guarded = recovery.first(query(1), sent, possible_old=history)
        timing = FirstReply(query(1), sent, possible_old=())
        new.sock.sendall(query(1))
        first = second = None
        while timing.state in ("reading", "holding"):
            try:
                data = new.read_until(257, timing.deadline + 1)
            except TimeoutError:
                data = None
            at = now()
            if data:
                if first is None:
                    first = at - sent
                else:
                    second = at - sent
            timing.advance(at, data)
            guarded.advance(at, data)
        elapsed = now() - sent
        status = timing.state
        if timing.result:
            marker = struct.unpack_from(">H", timing.result, 3)[0]
            status = {1000: "old", 3000: "new"}[marker]
        strict = guarded.state
        if guarded.result is not None:
            require(guarded.result == timing.result and status == "new", "stale delivery")
            strict = "new"
        final = discard(guarded, new, now)
        require(final.reason == "eof", "unconfirmed final close")
        print("done", file=control, flush=True)
        return (end.discarded, end.closed_ms - cancelled, up - end.closed_ms,
                sent - up, ignored, first if first is not None else -1,
                second if second is not None else -1, elapsed, status, strict)
    finally:
        new.close()


def run(position, old_ms, fresh_ms, scenario):
    require(socket.if_nameindex() == [(1, "lo")], "isolated loopback required")
    require(hashlib.sha256(Path("Gateway291.jar").read_bytes()).hexdigest() == GATEWAY,
            "wrong Gateway component")
    args = ["java", "-Xmx128m", "-XX:ActiveProcessorCount=2", "-Djava.awt.headless=true",
            "-Duser.home=/lab", "-Djava.net.preferIPv4Stack=true", "-cp", ".:Gateway291.jar",
            "DrainReplay", str(position), str(old_ms), str(fresh_ms), scenario]
    # One fixed history for each entire series, including absent duplicates.
    # The different-size series presupposes that only a 37-byte reply can
    # arrive late. Never infer that restriction from a cancellation alone.
    history = {"cycle": SIZES, "different": (37,)}[scenario]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True) as proc:
        try:
            require(any(line.strip() == "READY" for line in proc.stdout), "startup")
            result = trial(proc.stdin, position, history)
            log = proc.communicate(timeout=4)[0]
            # Keep lab timing failures distinct from rejections by the gateway.
            require("Client already connected" not in log, "busy client")
            if proc.returncode != 0 or "DONE" not in log.splitlines():
                reasons = ("request timing", "missing read", "query mismatch",
                           "missing EOF confirmation", "missing end", "extra transmission")
                raise ValueError(next((r for r in reasons if r in log), "peer verification"))
        finally:
            if proc.poll() is None:
                proc.terminate()
    print(scenario, position, old_ms, fresh_ms, *result, sep=",")


if __name__ == "__main__":
    run(*map(int, sys.argv[1:4]), sys.argv[4])

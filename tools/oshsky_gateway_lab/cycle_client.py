"""Throughput experiment in a loopback-only laboratory with a known input.

Ordinary unprefixed replies intentionally test a proposed shortcut. The scorer
detects a stale, CRC-valid answer that the shortcut itself cannot recognise.
Never a source of tag values. The only client is created inside the experiment.
"""
import hashlib
from pathlib import Path
import socket
import struct
import subprocess
import sys

if __name__ == "__main__" and not __package__:
    path = Path(__file__).resolve().parent
    sys.path.insert(0, str(path.parent))
    __package__ = path.name

from .association import SIZES
from .bridge import Outcome, PART_MS
from .bridge_client import Pair, Upstream, answer, receive_exact, turn
from .combined_client import GATEWAY, PAUSE_MS, now, require
from .drain import FirstReply, Recovery
from .drain_client import pause
from .drain_trials import framed
from .zero_stream import ReadStream, Rejected


def query(index):
    return framed(struct.pack(">BBHH", 1, 3, 100 + 32*(index+1), (SIZES[index]-5)//2))


def read(pair, index, hold):
    """One simulated query in a continuous connection. No resynchronisation."""
    gate = ReadStream()
    try:
        start = now()
        raw = None
        while raw is None:
            side, data = pair.event(start+2000)
            if side != "client":
                raise Rejected("unexpected traffic")
            raw = gate.request(data, now())
        if raw != query(index):
            raise Rejected("wrong request")
        # The assumption of unambiguous normal traffic is expressly tested
        # by the unmarked stale control. A leading zero is always suspect.
        sent = now()
        gate = FirstReply(raw, sent, hold=hold, possible_old=())
        pair.peer.sendall(raw)
        first = None
        leading = False
        while gate.state in ("reading", "holding"):
            waiting = gate.state == "reading"
            until = gate.deadline + int(not waiting)
            if waiting and first is not None:
                until = min(until, first+PART_MS+1)
            side, data = pair.event(until)
            at = now()
            if side == "client" or (not waiting and side != "tick"):
                raise Rejected("conflict")
            if at >= sent + 5000:
                raise Rejected("timeout")
            if waiting and data and first is None:
                first, leading = at, data[0] == 0
                if leading:
                    gate.possible_old = frozenset(SIZES)
            if waiting and first is not None and at-first > PART_MS:
                raise Rejected("incomplete")
            gate.advance(at, data)
        if gate.result is not None:
            require(not leading, "suspect delivery")
            pair.deliver(gate.result)
        return gate.state, gate
    except Rejected as error:
        return str(error), gate


def cycles(caller, pair, index, hold):
    counters = []
    for i in range(36):
        if i == 18:
            pause(now() + PAUSE_MS)
        caller.sendall(query(i % 18))
        status, gate = read(pair, i % 18, hold)
        require(status == "accepted", "ordinary frame")
        expected = answer(SIZES[i % 18], 3000+i)
        require(receive_exact(caller, len(expected)) == expected, "altered stream")
        if i % 18 == 12:
            counters.append(now())
    # Challenge the warm connection with a repeat of one of its 18 queries.
    caller.sendall(query(index))
    status, gate = read(pair, index, hold)
    if status == "accepted":
        data = receive_exact(caller, SIZES[index])
        status = {answer(len(data), 4000): "new", answer(len(data), 3000+index): "old"}[data]
    recovery = Recovery(gate, pair.peer, now)
    require(recovery.closed.reason == "eof", "no end")
    return counters[1]-counters[0], Outcome(status, 0, recovery, frozenset(SIZES))


def trial(control, size, hold):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(2)
        with socket.create_connection(listener.getsockname(), timeout=2) as caller:
            with listener.accept()[0] as downstream:
                listener.close()
                downstream.settimeout(2)
                upstream = Upstream()
                try:
                    interval, end = cycles(caller, Pair(downstream, upstream, None),
                                           SIZES.index(size), hold)
                finally:
                    upstream.close()
            require(caller.recv(1) == b"", "unexpected data")
    print("closed", file=control, flush=True)
    pause(end.recovery.closed.closed_ms + 3000)
    new = turn(27, SIZES, end)
    require(new.status == "accepted", "check failed")
    return interval, end.status, new.recovery.closed.closed_ms-end.recovery.closed.closed_ms


def run(fault, size, gap, hold):
    require(socket.if_nameindex() == [(1, "lo")], "isolated loopback required")
    require(hashlib.sha256(Path("Gateway291.jar").read_bytes()).hexdigest() == GATEWAY,
            "wrong Gateway component")
    require(hold in (0, 500), "hold")
    args = ["java", "-Xmx128m", "-XX:ActiveProcessorCount=2", "-Djava.awt.headless=true",
            "-Duser.home=/lab", "-Djava.net.preferIPv4Stack=true", "-cp", ".:Gateway291.jar",
            "CycleReplay", fault, str(size), str(gap)]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True) as proc:
        try:
            require(any(line.strip() == "READY" for line in proc.stdout), "startup")
            result = trial(proc.stdin, size, hold)
            log = proc.communicate("done\n", timeout=4)[0]
            require(proc.returncode == 0 and "DONE" in log.splitlines(), "peer verification")
        finally:
            if proc.poll() is None:
                proc.terminate()
    print(fault, size, gap, hold, *result, sep=",")


if __name__ == "__main__":
    run(sys.argv[1], *map(int, sys.argv[2:]))

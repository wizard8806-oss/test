"""Single-use FC03 lab bridge. No socket creation or station configuration.

The lab supplies a pair of independently cancellable byte streams and a clock.
Every exchange owns its upstream until bounded cleanup finishes, even when
the simulator disappears. No request or partial reply is carried over.
"""
from dataclasses import dataclass
from typing import FrozenSet, Optional

from .drain import FirstReply, QUIET_MS, Recovery
from .drain_trials import request
from .zero_stream import ReadStream, Rejected


PART_MS = 500
AFTER_ZERO_MS = 1500
# All response sizes in the 18-read V4 cycle plus the unused 27-byte control.
LAB_SIZES = (7, 9, 13, 15, 17, 23, 25, 27, 37, 39, 41, 45, 57)


@dataclass(frozen=True)
class Outcome:
    status: str
    received: int
    recovery: Recovery
    possible_old: Optional[FrozenSet[int]]


def exchange(pair, size, *, history, previous=None):
    """Exactly one caller-supplied synthetic query. No automatic retries.

    pair.event(until) returns ('client'|'peer', bytes) or ('tick', None)
    on timeout, with downstream cancellation taking priority. An empty byte
    string is EOF. Only an independently supplied complete history can allow
    a result. Never drop earlier sizes when changing the downstream client.
    """
    return _exchange(pair, size, history, previous, adaptive=False)


def exchange_adaptive(pair, size, *, history, previous=None):
    """Experimental one-shot variant. Same history and EOF contract as exchange.

    Only skip the second-frame hold for a prompt, whole, unprefixed response
    with no known source of a stale frame of that length. A reconnect always
    keeps the hold. Neither elapsed time nor CRC proves the origin of a frame.
    """
    return _exchange(pair, size, history, previous, adaptive=True)


def exchange_after_zero(pair, size, *, history, previous=None):
    """Allow up to 1500 ms to complete a zero-prefixed response in the lab.

    The very first byte starts a single fixed window. The post-frame hold,
    the overall deadline and the provenance checks are unchanged.
    """
    return _exchange(pair, size, history, previous, adaptive=True, zero_ms=AFTER_ZERO_MS)


def _exchange(pair, size, history, previous, *, adaptive, zero_ms=PART_MS):
    if type(size) is not int or size not in LAB_SIZES:
        raise ValueError("lab size")
    expected = request(size)
    if history is not None:
        history = frozenset(history)
    if previous is not None:
        if previous.possible_old is None:
            history = None
        elif history is not None:
            history |= previous.possible_old
    gate = ReadStream()
    received = 0
    result = None
    status = "cancelled"
    try:
        start = pair.now()
        if previous is not None:
            previous.recovery.connected(start)
        raw = None
        while raw is None:
            side, data = pair.event(start + 5000)
            at = pair.now()
            if at >= start + 5000 or side != "client":
                raise Rejected("no single request")
            raw = gate.request(data, at)
        if raw != expected:
            raise Rejected("outside fixture")
        if previous is not None and pair.now() < start + QUIET_MS:
            side, _ = pair.event(start + QUIET_MS)
            if side != "tick":
                raise Rejected("early traffic")
        sent = pair.now()
        if previous is None:
            gate = FirstReply(raw, sent, possible_old=history)
        else:
            gate = previous.recovery.first(raw, sent, possible_old=history)
        pair.peer.sendall(raw)
        partial_end = None
        while gate.state in ("reading", "holding"):
            holding = gate.state == "holding"
            until = gate.deadline + int(holding)
            if not holding and partial_end is not None:
                until = min(until, partial_end + 1)
            side, chunk = pair.event(until)
            at = pair.now()
            if at >= sent + 5000:
                raise Rejected("timeout")
            if side == "client":
                raise Rejected("overlap" if chunk else "cancelled")
            if side == "peer":
                received += len(chunk)
                if holding:
                    raise Rejected("second")
                if partial_end is None:
                    partial_end = at + (zero_ms if chunk[:1] == b"\0" else PART_MS)
                    if (adaptive and previous is None and history is not None
                            and size not in history and at - sent < PART_MS
                            and len(chunk) == size and chunk[:2] == raw[:2]):
                        # FirstReply still checks the byte count, CRC, absolute
                        # deadline and history. No later fragment can opt in.
                        gate.hold = 0
            if not holding and partial_end is not None and at > partial_end:
                raise Rejected("incomplete")
            gate.advance(at, chunk)
        status, result = gate.state, gate.result
    except Rejected as error:
        status = str(error)
    except OSError:
        status = "io"
    finally:
        recovery = Recovery(gate, pair.peer, pair.now)
    closed = recovery.closed
    if result is not None and (closed.reason != "eof" or closed.discarded):
        status = "unconfirmed end"
    elif result is not None and adaptive and closed.closed_ms >= sent + 5000:
        status = "timeout"
    elif result is not None:
        try:
            pair.deliver(result)
        except OSError:
            status = "delivery failed"
    return Outcome(status, received, recovery, None if history is None else history | {size})

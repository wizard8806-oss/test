"""One cancelled laboratory FC03 read, bounded discard and a guarded first reply.

No endpoint selection, connection, sending or automatic retries here. A lab
adapter supplies a monotonic millisecond clock and a receive-only interface.
"""
from dataclasses import dataclass

from .zero_stream import ReadStream, Rejected


DRAIN_MS = 500
LIMIT = 512
RECONNECT_MS = 3000
QUIET_MS = 200
HOLD_MS = 500


@dataclass(frozen=True)
class CloseResult:
    reason: str
    discarded: int
    closed_ms: int


def discard(stream, peer, now):
    """Retire first, finish sending, discard until EOF and always close.

    read_until takes an absolute deadline, never a fresh timeout per chunk.
    One extra byte distinguishes exactly LIMIT bytes followed by EOF from
    overflow. No discarded byte is offered to any parser.
    """
    stream.retire()
    started = now()
    deadline = started + DRAIN_MS
    last = started
    size = 0
    reason = "timeout"
    try:
        peer.finish_sending()
        while True:
            at = now()
            if at < last:
                reason = "clock"
                break
            if at >= deadline:
                break
            piece = peer.read_until(LIMIT + 1 - size, deadline)
            last = now()
            if last < at:
                reason = "clock"
                break
            if not isinstance(piece, bytes):
                reason = "invalid"
                break
            size += len(piece)
            if size > LIMIT:
                reason = "overflow"
                break
            if last >= deadline:
                break
            if not piece:
                reason = "eof"
                break
    except TimeoutError:
        reason = "timeout"
    except OSError:
        reason = "io"
    finally:
        try:
            peer.close()
        except OSError:
            reason = "close"
    closed = now()
    if closed < last:
        reason = "clock"
    elif reason == "eof" and closed >= deadline:
        reason = "timeout"
    return CloseResult(reason, size, closed)


class FirstReply:
    """Hold one validated answer. A second chunk at the boundary also vetoes it.

    possible_old is the set of *wire lengths* that might arrive from the
    previous client. Unknown history is ambiguous. An empty set is used by
    the lab only for measuring the legacy timing rule without that safeguard.
    """

    def __init__(self, request, sent, *, hold=HOLD_MS, possible_old=None):
        if type(hold) is not int or hold < 0:
            raise ValueError("hold")
        self.parser = ReadStream()
        if self.parser.request(request, sent) is None:
            raise Rejected("incomplete request")
        self.deadline = sent + 5000
        self.hold = hold
        self.possible_old = None if possible_old is None else frozenset(possible_old)
        self._last = sent
        self._candidate = None
        self.state = "reading"
        self.result = None

    def _end(self, reason):
        self._candidate = None
        self.parser.retire()
        self.state = reason

    def retire(self):
        self.result = None
        self._end("cancelled")

    def advance(self, at, chunk=None):
        """A missing chunk is a clock tick. Empty bytes mean peer closure."""
        if self.state not in ("reading", "holding"):
            raise Rejected("terminal read")
        if type(at) is not int or at < self._last:
            self._end("clock")
            return
        self._last = at
        if self.state == "reading":
            try:
                if chunk is None:
                    self.parser.tick(at)
                    return
                frame = self.parser.reply(chunk, at)
            except Rejected as error:
                self._end(str(error))
                return
            if frame is None:
                return
            if frame[1] != 3:
                self._end("exception")
                return
            if at + self.hold >= self.deadline:
                self._end("timeout")
                return
            self._candidate = frame
            self.deadline = at + self.hold
            self.state = "holding"
            if self.hold:
                return
        elif at <= self.deadline:
            if chunk is not None:
                self._end("second")
            return
        if self.possible_old is None or len(self._candidate) in self.possible_old:
            self._end("ambiguous")
        else:
            self.result = self._candidate
            self._end("accepted")


class Recovery:
    """One old channel, at most one new read, never a retry of a write."""

    def __init__(self, stream, peer, now):
        self.closed = discard(stream, peer, now)
        self._connected = None
        self._spent = False

    def connected(self, at):
        if (self.closed.reason != "eof" or self._connected is not None or
                type(at) is not int or at < self.closed.closed_ms + RECONNECT_MS):
            raise Rejected("reconnect blocked")
        self._connected = at

    def first(self, request, sent, *, possible_old=None):
        if (self._spent or self._connected is None or type(sent) is not int
                or sent < self._connected + QUIET_MS):
            raise Rejected("read blocked")
        self._spent = True
        return FirstReply(request, sent, possible_old=possible_old)

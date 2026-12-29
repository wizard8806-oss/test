"""Offline integration trials. Only synthetic byte queues and a virtual clock."""
from collections import Counter
from itertools import product
import struct

from .drain import Recovery
from .zero_stream import ReadStream, Rejected, crc16


def framed(body):
    return body + struct.pack("<H", crc16(body))


def request(size):
    return framed(struct.pack(">BBHH", 1, 3, 132, (size - 5) // 2))


def response(size, marker):
    return framed(bytes((1, 3, size - 5)) + struct.pack(">H", marker) * ((size - 5) // 2))


class Queue:
    """EOF must be supplied explicitly. Missing events represent silence."""

    def __init__(self, events):
        self.events = iter(events)
        self.ms = 0
        self.ended = self.closed = False

    def now(self):
        return self.ms

    def finish_sending(self):
        self.ended = True

    def read_until(self, limit, deadline):
        assert self.ended and not self.closed
        at, payload = next(self.events, (deadline, None))
        self.ms = min(at, deadline)
        if at >= deadline:
            raise TimeoutError
        if isinstance(payload, OSError):
            raise payload
        return payload[:limit]

    def close(self):
        self.closed = True


def cancelled(size=37):
    stream = ReadStream()
    stream.request(request(size), 0)
    stream.reply(b"\0", 0)
    return stream


def recover(events):
    stream = cancelled()
    queue = Queue(events)
    result = Recovery(stream, queue, queue.now)
    assert stream.closed and queue.ended and queue.closed
    return result


def controls():
    good = [[(1, b"")], [(1, bytes(512)), (499, b"")]]
    for size in (7, 13, 37, 57):
        block = response(size, 1700)
        good.extend([[(2, block), (4, b"")],
                     [(1, block[:1]), (2, block[1:]), (3, b"")],
                     [(2, block * 2), (20, b"")]])
    for events in good:
        result = recover(events)
        assert result.closed.reason == "eof"
        assert result.closed.discarded == sum(len(data) for _, data in events)
    bad = [([], "timeout"), ([(500, b"")], "timeout"),
           ([(400, b"a"), (490, b"b"), (510, b"")], "timeout"),
           ([(10, bytes(513))], "overflow"),
           ([(10, bytes(512)), (11, b"x")], "overflow"),
           ([(1, OSError())], "io")]
    for events, reason in bad:
        recovery = recover(events)
        assert recovery.closed.reason == reason
        try:
            recovery.connected(9000)
        except Rejected:
            continue
        raise AssertionError("automatic retry allowed after failed cleanup")
    return len(good), len(bad)


def grid(*, old_size=13, history=None):
    """No source label is available to the receiver. Markers are scored here."""
    old_times = (2900, 3050, 3150, 3250, 3400, 3650, 3950, 4250, None)
    fresh_times = (120, 250, 319, 600, None)
    old = response(old_size, 1000)
    new = response(13, 3000)
    counts = Counter()
    for old_at, delay in product(old_times, fresh_times):
        recovery = recover([(1, response(37, 1700)), (2, b"")])
        base = recovery.closed.closed_ms
        recovery.connected(base + 3000)
        sent = base + 3200
        window = recovery.first(request(13), sent, possible_old=history)
        events = []
        if old_at is not None and base + old_at >= sent:
            events.append((base + old_at, old))
        if delay is not None:
            events.append((sent + delay, new))
        for at, data in sorted(events):
            window.advance(at, data)
            if window.state not in ("reading", "holding"):
                break
        if window.state in ("reading", "holding"):
            window.advance(window.deadline + 1)
        if window.result is None:
            counts["rejected"] += 1
        elif window.result == new:
            counts["fresh"] += 1
        elif window.result == old:
            counts["old_alone" if delay is None else "old_with_fresh"] += 1
        else:
            raise AssertionError("unrecognized result")
        if delay is not None and window.result != new:
            counts["missed"] += 1
    return tuple(counts[k] for k in ("fresh", "old_with_fresh", "old_alone", "rejected", "missed"))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("run without optimization")
    print("EOF and fault controls", controls())
    print("timing only", grid(history=()))
    print("same size possible", grid(history=(13, 37)))
    print("different size only", grid(old_size=37, history=(37,)))

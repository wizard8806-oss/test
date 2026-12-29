"""Deterministic two-ended harness. Only byte queues. No real-time sleeps."""
from collections import deque

from .bridge import LAB_SIZES, exchange
from .drain_trials import Queue, framed, request, response


class Pair:
    def __init__(self, events, end, start):
        self.events = deque(events)
        self.peer = Queue(end)
        self.peer.ms = start
        self.now = self.peer.now
        self.requests = []
        self.delivered = []
        self.peer.sendall = self.requests.append

    def event(self, until):
        if self.events and self.events[0][0] <= until:
            self.peer.ms, source, data = self.events.popleft()
            return source, data
        self.peer.ms = until
        return "tick", None

    def deliver(self, data):
        assert self.peer.ended and self.peer.closed
        self.delivered.append(data)


def run(events, size=13, *, end=None, start=0, history=(), previous=None):
    if end is None:
        # Default EOF immediately after shutdown, at the current virtual time.
        end = ()
    pair = Pair(events, end, start)
    if not end:
        pair.peer.read_until = lambda count, deadline: b""
    result = exchange(pair, size, history=history, previous=previous)
    assert pair.peer.closed and pair.peer.ended and len(pair.requests) <= 1
    assert all(q == request(size) for q in pair.requests)
    assert bool(pair.delivered) == (result.status == "accepted")
    return pair, result


def matrix():
    good = rejected = cancellations = writes = 0
    for size in LAB_SIZES:
        query = request(size)
        body = response(size, 3000)
        for prefix in (b"", b"\x00"):
            data = prefix + body
            for index in range(1, len(data)):
                first = [(0, "client", query), (30, "peer", data[:index])]
                for gap in (1, 125, 312, 500, 501):
                    events = first + [(30 + gap, "peer", data[index:])]
                    for history in ((), (size,), None):
                        pair, _ = run(events, size, history=history)
                        allowed = history == () and gap <= 500
                        assert pair.delivered == ([body] if allowed else [])
                        good += int(allowed)
                        rejected += int(not allowed)
                tail = data[index:]
                pair, result = run(first + [(31, "client", b"")], size,
                                   end=((32, tail), (33, b"")))
                assert not pair.delivered and result.status == "cancelled"
                assert result.recovery.closed.discarded == len(tail)
                cancellations += 1
        for function in (6, 16):
            invalid = framed(query[:1] + bytes((function,)) + query[2:6])
            for index in range(1, 8):
                pair, _ = run([(0, "client", invalid[:index]), (1, "client", invalid[index:])], size)
                assert not pair.requests and not pair.delivered
                writes += 1
    return good, rejected, cancellations, writes


if __name__ == "__main__":
    print("complete rejected cancelled blocked_functions")
    print(*matrix())

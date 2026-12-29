"""Offline attribution tests. Virtual replies only, no ports or device map.

The scoring harness knows the source. RTU selectors receive only the frames
and times seen by the simulated client. The extended model has an extra
return field outside RTU, supplied by a hypothetical source.
"""
from collections import Counter
from itertools import product
import struct

from .association import SIZES
from .drain import FirstReply
from .drain_trials import request, response
from .zero_stream import ReadStream, Rejected


def decode(size, wire):
    """Each candidate is already delimited by the fixture, never by TCP."""
    parser = ReadStream()
    parser.request(request(size), 0)
    frame = parser.reply(wire, 1)
    if frame is None or frame[1] != 3:
        raise Rejected("not a complete normal reply")
    return frame


class Outstanding:
    """Experimental accounting on an exclusively observed, initially empty line.

    Keep state over disconnects. The plain variant assumes at most one reply
    per query. The distinct variant also allows exact copies but assumes no
    re-execution, no unrelated frames and an unbounded, lossless history.
    """

    def __init__(self, *, clean, distinct=False):
        self.known = clean is True
        self.left = Counter()
        self.seen = set() if distinct else None

    def attempt(self, size, wires):
        # One new send, followed by zero or more complete candidates.
        # An ambiguous attempt can clear debt but can never deliver data.
        if not self.known:
            return None
        prior = self.left[size]
        self.left[size] += 1
        for wire in wires:
            try:
                frame = decode(size, wire)
            except Rejected:
                self.known = False
                return None
            if self.seen is not None:
                if frame in self.seen:
                    continue
                self.seen.add(frame)
            if self.left[size] == 0:
                self.known = False
                return None
            self.left[size] -= 1
        if not prior and len(wires) == 1 and self.left[size] == 0:
            return 0
        return None


def held(size, sent, observations, history):
    gate = FirstReply(request(size), sent, possible_old=history)
    for at, data in observations:
        if gate.state not in ("reading", "holding"):
            break
        gate.advance(at, data)
    if gate.state == "holding":
        gate.advance(gate.deadline + 1)
    return 0 if gate.state == "accepted" else None


def select_rtu(size, sent, observations, last):
    """One unresolved earlier request of this length. Return indices, not values."""
    frames = [decode(size, data) for _, data in observations]
    return {
        "strict": held(size, sent, observations, SIZES),
        "first": 0 if frames else None,
        "hold500": held(size, sent, observations, ()),
        "changed": next((i for i, frame in enumerate(frames) if frame != last), None),
    }


# Hypothetical extra field. The same serial in a different source session
# must not match. No normal RTU response supplies either of these fields.
LABEL = struct.Struct(">II")


def select_extended(size, sent, wanted, envelopes):
    """An exact returned identity is required in addition to normal validation."""
    if wanted is None or len(wanted) != LABEL.size:
        return None
    hits = []
    for i, (at, data) in enumerate(envelopes):
        if not sent <= at < sent + 5000 or len(data) <= LABEL.size:
            return None
        try:
            decode(size, data[LABEL.size:])
        except Rejected:
            return None
        if data[:LABEL.size] == wanted:
            hits.append(i)
    return hits[0] if len(hits) == 1 else None


def cases():
    # A previous answer may differ from the last *delivered* sample.
    levels = ((3000, 3000), (3001, 3001), (3001, 3002), (3002, 3001))
    for size, wait, prefix, values, order in product(
            SIZES, (3000, 10000), (b"", b"\x00"), levels, ("A", "B", "AB", "BA")):
        sent = wait + 200
        times = (sent + 319, sent + 577)
        wire = {k: prefix + response(size, v) for k, v in zip("AB", values)}
        # Capture each label at synthetic query issuance, before scheduling.
        keys = {"A": LABEL.pack(1, 18), "B": LABEL.pack(2, 18)}
        envelopes = [(at, keys[k] + wire[k]) for at, k in zip(times, order)]
        plain = [(at, frame[LABEL.size:]) for at, frame in envelopes]
        yield size, sent, keys["B"], plain, envelopes, order


def matrix():
    result = {}
    for size, sent, wanted, plain, envelopes, origin in cases():
        picks = select_rtu(size, sent, plain, response(size, 3000))
        picks["source"] = select_extended(size, sent, wanted, envelopes)
        # Negative control: attaching today's label when any packet arrives.
        relabelled = [(at, wanted + wire) for at, wire in plain]
        picks["local"] = select_extended(size, sent, wanted, relabelled)
        for policy, index in picks.items():
            selected = None if index is None else origin[index]
            counts = result.setdefault(policy, Counter())
            counts.update(trials=1, old=int("A" in origin), fresh=int("B" in origin),
                          stale=int(selected == "A"), delivered=int(selected == "B"),
                          lost=int("B" in origin and selected != "B"))
    return result


if __name__ == "__main__":
    fields = ("trials", "old", "fresh", "stale", "delivered", "lost")
    print("policy", *fields, sep=",")
    for name, values in matrix().items():
        print(name, *(values[f] for f in fields), sep=",")

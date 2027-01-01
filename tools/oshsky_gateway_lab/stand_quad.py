"""Synthetic 26-word Stand reply. No I/O, PLC address or operating profile.

The caller supplies an independently identified route, coherent block, RTC
convention and calibration. A matching trailer is necessary but cannot prove
atomicity. A new PLC receipt cannot identify the originating request or date
the physical measurement. There is no per-drive link or sensor quality here.
"""
from dataclasses import dataclass, field
from datetime import datetime
from struct import Struct

from .drain_trials import framed
from .stand_rtc import Format, interpret
from .station_rtc import Sample, Trust
from .zero_stream import Rejected, valid_crc


WORDS = Struct(">26H")
HEADER = bytes((1, 3, WORDS.size))
SIZE = 5 + WORDS.size


def _check(words):
    if (not isinstance(words, (list, tuple)) or len(words) != 26
            or any(type(w) is not int or not 0 <= w <= 65535 for w in words)):
        raise Rejected("words")


def wire(words):
    """Frame a lab image, including deliberately inconsistent test fixtures."""
    _check(words)
    return framed(HEADER + WORDS.pack(*words))


@dataclass(frozen=True)
class Block:
    words: tuple
    convention: Format
    stamp: datetime = field(init=False)

    def __post_init__(self):
        if type(self.words) is not tuple:
            raise Rejected("immutable words required")
        w = self.words
        _check(w)
        if w[:3] != w[-3:]:
            raise Rejected("publication boundary")
        if type(self.convention) is not Format or w[3] & 15 != 4:
            raise Rejected("RTC not confirmed")
        candidate, = interpret(w[4:11], self.convention)
        object.__setattr__(self, "stamp", candidate.stamp)

    @property
    def revision(self):
        return self.words[0] | (self.words[1] << 16)

    @property
    def epoch(self):
        return self.words[2]

    @property
    def samples(self):
        return tuple(self.words[i:i+3] for i in range(11, 23, 3))

    @property
    def pressure_counts(self):
        return self.words[11:23:3]


def decode(*chunks, convention):
    """Check one complete input window. Never search inside a larger reply."""
    data = bytearray()
    for part in chunks:
        if not isinstance(part, (bytes, bytearray)) or not part or len(data)+len(part) > SIZE:
            raise Rejected("fragment")
        data.extend(part)
    if len(data) != SIZE or data[:3] != HEADER or not valid_crc(data):
        raise Rejected("frame")
    return Block(WORDS.unpack(data[3:-2]), convention)


@dataclass(frozen=True)
class Receipt:
    channel: int
    count: int
    raw: int
    tick: int
    hundredths_bar: int
    upper_ms: int


def receive(data, previous, *, convention, trust, now):
    """Compare two complete replies, returning new receptions in drive order.

    Previous must be the last trusted image in the same uninterrupted session.
    Re-anchor on any route loss, clock adjustment, restart or counter ambiguity.
    Do not reuse a rejected reference. Multiple receives between publications
    yield at most one value per drive. None means no qualifying new receipt.
    """
    old = decode(previous, convention=convention)
    block = decode(data, convention=convention)
    if type(trust) is not Trust or type(trust.boot) is not int or old.epoch != block.epoch:
        raise Rejected("reference")
    span = (block.revision - old.revision) & 0xffffffff
    seconds = int((block.stamp - old.stamp).total_seconds())
    if not 0 < span < 32768 or seconds <= 0 or abs(seconds-span) > 1:
        raise Rejected("publication sequence")
    # Sample is Trust's normalized clock representation, not a wire layout.
    clock = Sample((0, 0, 0, block.epoch), block.stamp)
    _, upper = trust.age(clock, now)

    results = []
    for i, (count, raw, tick) in enumerate(block.samples):
        delta = (count - old.pressure_counts[i]) & 65535
        lag = (block.revision - tick) & 65535
        # A successful reception between ticks may still carry the previous
        # low word. Include its entire unknown phase in the age bound.
        age = upper + 1000*lag + 999
        if not 0 < delta < 32768 or not 200 <= raw <= 1000 or lag > span or age >= 5000:
            results.append(None)
        else:
            results.append(Receipt(i+1, count, raw, tick, 2*(raw-200), age))
    return tuple(results)

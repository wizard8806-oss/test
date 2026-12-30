"""Stand 80-word lab image. Decode synthetic FC03 replies only.

This format has no station identifier, request nonce or pressure sample time.
The caller supplies an independently verified route, coherent capture, RTC
convention and clock reference. No transport or target register is defined.
"""
from dataclasses import dataclass, field
from datetime import datetime
from struct import Struct

from .drain_trials import framed
from .stand_rtc import Format, interpret
from .station_rtc import Sample, Trust
from .zero_stream import Rejected, valid_crc


SLICES = ((2840, 1), (2329, 1), (2302, 7), (2500, 14), (2550, 5),
          (2800, 9), (2816, 9), (3610, 18))
SOURCES = tuple(i for start, count in SLICES for i in range(start, start + count))
WORDS = Struct(">80H")
SIZE = WORDS.size + 5
HEADER = bytes((1, 3, WORDS.size))


def _check_words(words):
    if len(words) != 80 or any(type(v) is not int or not 0 <= v <= 65535 for v in words):
        raise Rejected("words")


def wire(words):
    """Frame a test fixture, including deliberately inconsistent images."""
    _check_words(words)
    return framed(HEADER + WORDS.pack(*words))


@dataclass(frozen=True)
class Block:
    words: tuple
    convention: Format
    stamp: datetime = field(init=False)

    def __post_init__(self):
        w = self.words
        if type(w) is not tuple:
            raise Rejected("immutable words required")
        _check_words(w)
        if w[:3] != w[-3:]:
            raise Rejected("publication boundary")
        if type(self.convention) is not Format or w[5] & 15 != 4:
            raise Rejected("RTC not confirmed")
        candidate, = interpret(w[6:13], self.convention)
        object.__setattr__(self, "stamp", candidate.stamp)
        r = self.registers
        if r[2329] != 27110 or r[2554] != 32:
            raise Rejected("map")

    @property
    def registers(self):
        return dict(zip(SOURCES, self.words[13:77], strict=True))

    @property
    def revision(self):
        # Low word first, high byte first within each word. Both parities valid.
        return self.words[0] | (self.words[1] << 16)

    @property
    def epoch(self):
        return self.words[2]

    @property
    def pressure_counts(self):
        return self.words[3:5]


def decode(*chunks, convention):
    """Validate a complete, bounded input window, with no extra prefix or tail."""
    data = bytearray()
    for part in chunks:
        if not isinstance(part, (bytes, bytearray)) or not part or len(data) + len(part) > SIZE:
            raise Rejected("fragment")
        data.extend(part)
    if len(data) != SIZE or data[:3] != HEADER or not valid_crc(data):
        raise Rejected("frame")
    return Block(WORDS.unpack(data[3:-2]), convention)


@dataclass(frozen=True)
class Values:
    age_ms: tuple[int, int]  # image only
    pressure_raw: int       # diagnostic R2302, no claim about sensor freshness
    pressure_quality_raw: int
    pressure_channel_raw: int
    run_mask: int | None    # command outputs, not proof of rotation
    alarms: int
    hz_tenths: tuple
    faults: tuple


def _forward(now, old):
    return 0 < ((now - old) & 65535) < 32768


def admit(block, previous, *, trust, now):
    """Require an earlier accepted reference in the same uninterrupted epoch.

    Re-evaluate at display time. Restart, lost route, RTC adjustment or change
    of clock reference invalidates history. A recent frame may still be a reply
    to an earlier request. Pressure completions do not identify the selected
    sample, so even two increasing counters never qualify the raw pressure.
    """
    if (type(block) is not Block or type(previous) is not Block or type(trust) is not Trust
            or type(trust.boot) is not int or previous.epoch != block.epoch
            or previous.convention != block.convention):
        raise Rejected("reference")
    r, old = block.registers, previous.registers
    # Both increments run on the same one-second edge. Withhold after a
    # half-range gap on the narrower counter until independently re-anchored.
    steps = (block.revision - previous.revision) & 0xffffffff
    ticks = (r[2840] - old[2840]) & 65535
    if steps != ticks or not 0 < steps < 32768 or block.stamp <= previous.stamp:
        raise Rejected("not advancing")
    # Both clocks count seconds. Allow one tick of phase quantization.
    # A jump or missed ticks require a fresh independent clock check.
    calendar_steps = int((block.stamp - previous.stamp).total_seconds())
    if abs(calendar_steps - steps) > 1:
        raise Rejected("clock discontinuity")
    # Trust.age uses the normalized RTC layout's boot word at index 3.
    clock = Sample((0, 0, 0, block.epoch), block.stamp)
    age = trust.age(clock, now)
    hz, faults = [], []
    for i in range(4):
        # Add the upper error of the whole-second PLC tick difference.
        drive_ticks = (r[3611] - r[3620+i]) & 65535
        lag = (r[2840] - r[3611]) & 65535
        span = (r[3611] - old[3611]) & 65535
        # A new sample cannot predate the earlier snapshot. Multiple
        # completions can share the same tick. Never compare signed words.
        ordered = (drive_ticks <= span and (old[3616+i] != 1 or
                   ((r[3620+i] - old[3620+i]) & 65535) < 32768))
        own = (ordered and r[3610] == old[3610] == 27428 and r[3616+i] == 1
               and _forward(r[3611], old[3611]) and r[3624+i] != 0
               and _forward(r[3624+i], old[3624+i])
               and (drive_ticks + lag)*1000 + 999 + age[1] < 5000)
        raw, q = r[2500+i], r[2510+i]
        good = (q == 1 and raw == 0) or (q == 2 and 1 <= raw <= 5990)
        current = r[2509] == 27401 and r[2508] == r[3611]
        hz.append(raw if own and good and current else None)
        faults.append(r[3612+i] if own else None)
    return Values(age, r[2302], r[2303], r[2308], r[2306] if r[2306] <= 15 else None,
                  r[2550] | ((r[2551] & 255) << 16), tuple(hz), tuple(faults))

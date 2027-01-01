"""In-memory receiver for the Stand 78-word publication. No device I/O.

The caller must establish the route, coherent source copy, clock convention
and independent calibration. Neither a CRC nor matching boundary words can
establish those facts. A PLC receipt does not date a sensor conversion.
"""
from dataclasses import dataclass, field
from struct import Struct

from . import stand_quad
from .drain_trials import framed
from .stand_rtc import Format
from .station_rtc import Sample
from .zero_stream import Rejected, valid_crc


SOURCES = (2840, 2329, *range(2300, 2309), *range(2500, 2514), *range(2550, 2555),
           2800, 2808, 2816, 2824, *range(3610, 3628))
WORDS = Struct(">78H")
HEADER = bytes((1, 3, WORDS.size))
SIZE = WORDS.size + 5


def _check(words):
    if (not isinstance(words, (tuple, list)) or len(words) != 78
            or any(type(v) is not int or not 0 <= v <= 65535 for v in words)):
        raise Rejected("words")


def wire(words):
    """Build a test frame, including deliberately inconsistent fixtures."""
    _check(words)
    return framed(HEADER + WORDS.pack(*words))


@dataclass(frozen=True)
class Block:
    words: tuple
    convention: Format
    quad: stand_quad.Block = field(init=False, repr=False)

    def __post_init__(self):
        if type(self.words) is not tuple:
            raise Rejected("immutable words required")
        _check(self.words)
        # Validate the original boundaries, calendar and all four triples.
        part = stand_quad.Block(self.words[:23] + self.words[75:], self.convention)
        object.__setattr__(self, "quad", part)
        r = self.registers
        if r[2329] != 27110 or r[2554] != 32:
            raise Rejected("map")
        if r[2840] != r[3611]:
            raise Rejected("inconsistent heartbeat")

    @property
    def registers(self):
        return dict(zip(SOURCES, self.words[23:75], strict=True))

    @property
    def revision(self):
        return self.quad.revision

    @property
    def epoch(self):
        return self.quad.epoch

    @property
    def stamp(self):
        return self.quad.stamp

    @property
    def samples(self):
        return self.quad.samples


def decode(*chunks, convention):
    """Require one exact FC03 reply. Never search for a frame inside a stream."""
    data = bytearray()
    for part in chunks:
        if not isinstance(part, (bytes, bytearray)) or not part or len(data)+len(part) > SIZE:
            raise Rejected("fragment")
        data.extend(part)
    if len(data) != SIZE or data[:3] != HEADER or not valid_crc(data):
        raise Rejected("frame")
    return Block(WORDS.unpack(data[3:-2]), convention)


@dataclass(frozen=True)
class Values:
    age_ms: tuple[int, int]
    pressure: tuple[stand_quad.Receipt | None, ...]
    run_mask: int | None  # PLC commands only, not proof of rotation
    alarms: int
    states: tuple[int | None, ...]  # raw status words
    hz_tenths: tuple[int | None, ...]
    faults: tuple[int | None, ...]


def receive(data, previous, *, convention, trust, now):
    """Require the last trusted reference in this uninterrupted session.

    Renew the reference after a restart, route or calibration loss. None
    means no qualifying receipt for this field. Re-evaluate at display time.
    """
    block = decode(data, convention=convention)
    old = decode(previous, convention=convention)
    r, prior = block.registers, old.registers
    span = (block.revision - old.revision) & 0xffffffff
    # R3611 equals R2840 in BOTH frames, so this checks all three advances.
    if (r[2840] - prior[2840]) & 65535 != span:
        raise Rejected("heartbeat sequence")
    # Both complete 78-word frames have passed CRC. Reframe only their
    # unmodified pressure fields for the shared epoch, age and receipt checks.
    pressure = stand_quad.receive(stand_quad.wire(block.quad.words),
                                  stand_quad.wire(old.quad.words),
                                  convention=convention, trust=trust, now=now)
    age = trust.age(Sample((0, 0, 0, block.epoch), block.stamp), now)
    # 65.I002 copies R2840 before 95.A100 increments it on this scan.
    freq_ok = r[2509] == 27401 and r[2508] == (r[3611] - 1) & 65535
    states, hz, faults = [], [], []
    for i in range(4):
        tick = r[3620+i]
        lag = (r[3611] - tick) & 65535
        delta = (r[3624+i] - prior[3624+i]) & 65535
        ordered = prior[3616+i] != 1 or (tick - prior[3620+i]) & 65535 < 32768
        # The native main-row counter skips zero. Its age and receipt
        # history are independent of the AI2 row on this same drive.
        fresh = (r[3610] == prior[3610] == 27428 and r[3616+i] == 1 and ordered
                 and r[3624+i] != 0 and 0 < delta < 32768 and lag <= span
                 and age[1] + 1000*lag + 999 < 5000)
        states.append(r[2800+8*i] if fresh else None)
        faults.append(r[3612+i] if fresh else None)
        raw, q = r[2500+i], r[2510+i]
        valid = (q == 1 and raw == 0) or (q == 2 and 1 <= raw <= 5990)
        hz.append(raw if fresh and freq_ok and valid else None)
    return Values(age, pressure, r[2306] if r[2306] <= 15 else None,
                  r[2550] | ((r[2551] & 255) << 16), tuple(states), tuple(hz), tuple(faults))

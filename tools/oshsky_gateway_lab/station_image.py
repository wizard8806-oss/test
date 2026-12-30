"""One simulated station FC03 reply. No target block address, I/O or driver.

The source supplies a coherent register copy, boot identity and pressure age.
These assumptions cannot be inferred from the ordinary RTU reply. Time in
this experiment is measured in synthetic whole seconds, one commit per tick.
"""
from dataclasses import dataclass
from struct import Struct

from .drain_trials import framed, request
from .zero_stream import ReadStream, Rejected


# Source addresses only. Destination positions are offsets within a Python tuple.
# Never export spare words as measurements.
SLICES = ((2840, 1), (2329, 1), (2302, 7), (2500, 14), (2550, 5),
          (2800, 1), (2808, 1), (2816, 1), (2824, 1), (3610, 18))
SOURCES = tuple(i for base, count in SLICES for i in range(base, base + count))
FORMAT = 0x5342
WORDS = Struct(f">{len(SOURCES) + 5}H")
SIZE = WORDS.size + 5
UNKNOWN = 0xffff


class PressureSamples:
    """A simulated completion is an event, never just a register change.

    Observe each scan. Supply a completion exactly once, with a channel and
    its scaled value, or None as the value for an unsuccessful acquisition.
    Invalidate on switching even when both sensors show the same pressure.
    """
    def __init__(self):
        self.channel = self.confirmed = self.last = None

    def update(self, second, *, channel, selected, available, display, completion=None):
        if self.last is not None and second < self.last:
            raise Rejected("clock")
        self.last = second
        if self.channel != channel or not available or channel not in (1, 2):
            self.confirmed = None
            self.channel = channel
            return UNKNOWN
        if completion is not None and completion[0] == channel:
            self.confirmed = (second, selected) if completion[1] == selected else None
        if self.confirmed is None or self.confirmed[1] != selected:
            self.confirmed = None
            return UNKNOWN
        if display != (selected, 1, channel):
            return UNKNOWN
        return min(UNKNOWN, second - self.confirmed[0])


def image(registers, *, version, boot, pressure_age):
    payload = tuple(registers[i] for i in SOURCES)
    result = (version, FORMAT, boot, pressure_age, *payload, version)
    if any(type(v) is not int or not 0 <= v <= UNKNOWN for v in result) or version & 1:
        raise Rejected("invalid publication")
    return result


def wire(row):
    return framed(bytes((1, 3, WORDS.size)) + WORDS.pack(*row))


def parse(*chunks):
    stream = ReadStream()
    stream.request(request(SIZE), 0)  # synthetic read in memory
    frame = None
    for part in chunks:
        frame = stream.reply(part, 1)
    if frame is None or frame[1] != 3:
        raise Rejected("incomplete or exception")
    row = WORDS.unpack(frame[3:-2])
    if row[0] & 1 or row[0] != row[-1] or row[1] != FORMAT:
        raise Rejected("invalid boundary or layout")
    r = registers(row)
    if r[2329] != 27110 or r[2554] != 32:
        raise Rejected("map")
    return row


def registers(row):
    return dict(zip(SOURCES, row[4:-1], strict=True))


def order(row, previous):
    """Classify already parsed images. Forward motion alone never means fresh."""
    if previous is None:
        return "no reference"
    if previous[2] != row[2]:
        return "boot changed"
    delta = (row[0] - previous[0]) & 65535
    if not delta:
        return "duplicate" if row == previous else "conflict"
    if delta >= 32768:
        return "old or ambiguous"
    return "advanced"


@dataclass(frozen=True)
class Anchor:
    """Independent simulation oracle. Never initialized from a received frame.

    'second' is the known exact generation time of 'row'. No clock drift or
    missed publication ticks. Assume no reuse of boot or full tick range in
    any possible in-flight reply. A real station has no such oracle here.
    """
    row: tuple
    second: int

    def age(self, row, now):
        elapsed = now - self.second
        ticks = (row[4] - self.row[4]) & 65535
        if (order(row, self.row) != "advanced" or not 0 < ticks <= elapsed < 16384
                or ((row[0] - self.row[0]) & 65535) != ticks * 2):
            raise Rejected("clock reference invalid")
        return elapsed - ticks


@dataclass(frozen=True)
class Values:
    pressure_cbar: int | None
    run_mask: int | None
    alarms: int
    native: tuple
    hz_tenths: tuple
    faults: tuple


def inspect(row, previous, anchor, now):
    """Conditional lab-only display. No zero substitution for unknown inputs."""
    if anchor is None or order(row, previous) != "advanced":
        raise Rejected("unconfirmed publication")
    delay = anchor.age(row, now)
    if delay >= 15:
        raise Rejected("late")
    r, old = registers(row), registers(previous)
    pressure = (r[2302] if r[2303] == 1 and r[2308] in (1, 2) and
                r[2302] <= 1600 and row[3] + delay < 15 else None)
    mask = r[2306] if r[2306] <= 15 else None
    alarms = r[2550] | ((r[2551] & 255) << 16)
    native, hz, faults = [], [], []
    for i in range(4):
        raw, q = r[2500 + i], r[2510 + i]
        # Deliberately conservative. Wait for another own successful read
        # before displaying any of that drive's data after the reference.
        age = (r[3611] - r[3620 + i]) & 65535
        seq = (r[3624 + i] - old[3624 + i]) & 65535
        own = (r[3610] == old[3610] == 27428 and r[3616 + i] == 1
               and r[3624 + i] != 0 and 0 < seq < 32768
               and 0 < ((r[3611] - old[3611]) & 65535) < 32768
               and age + delay + ((r[2840] - r[3611]) & 65535) < 5)
        quality = (q == 1 and raw == 0) or (q == 2 and 1 <= raw <= 5990)
        current = (own and r[2509] == 27401 and r[2508] == r[3611])
        native.append(r[2800 + 8*i] if own else None)
        hz.append(raw if current and quality else None)
        faults.append(r[3612 + i] if own else None)
    return Values(pressure, mask, alarms, tuple(native), tuple(hz), tuple(faults))

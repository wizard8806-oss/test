"""Offline 84-word fixture. No network access or operating profile.

Requires a coherent snapshot on an independently identified route. The caller
discards history on disconnect, restart or loss of the clock reference. An
accepted value dates the PLC's reception, never the sensor conversion.
"""
from dataclasses import dataclass
from struct import Struct

from .stand_block import Block, admit
from .zero_stream import Rejected, valid_crc

WORDS = Struct(">84H")
HEADER = bytes((1, 3, WORDS.size))
SIZE = 5 + WORDS.size


@dataclass(frozen=True)
class Receipt:
    channel: int
    count: int
    raw: int
    hundredths_bar: int
    upper_ms: int
    panel_raw: int  # diagnostic only, previous scan


def _parse(data, convention):
    if (type(data) is not bytes or len(data) != SIZE or data[:3] != HEADER
            or not valid_crc(data)):
        raise Rejected("pressure frame")
    w = WORDS.unpack(data[3:-2])
    base = Block(w[:77] + w[-3:], convention)
    if w[13] != w[60]:
        raise Rejected("tick mismatch")
    return base, (w[77:79], w[79:81])


def receive(data, previous, *, convention, trust, now):
    """Two independent, bounded windows in the same calibrated session.

    Require a new event since the earlier trusted publication. Call again
    with a current monotonic time before displaying a retained value.
    """
    block, samples = _parse(data, convention)
    old, _ = _parse(previous, convention)
    values = admit(block, old, trust=trust, now=now)
    ch = values.pressure_channel_raw
    if (ch not in (1, 2) or old.registers[2308] != ch
            or old.registers[2303] != 1 or values.pressure_quality_raw != 1):
        raise Rejected("selection")
    count = block.pressure_counts[ch-1]
    advance = (count - old.pressure_counts[ch-1]) & 65535
    if not 0 < advance < 32768:
        raise Rejected("no new completion")
    raw, tick = samples[ch-1]
    if not 200 <= raw <= 1000:
        raise Rejected("analogue range")
    current = block.registers[3611]
    span = (current - old.registers[3611]) & 65535
    lag = (current - tick) & 65535
    # At most one extra second for unknown phase within the receipt tick.
    upper = lag*1000 + 999 + values.age_ms[1]
    if lag > span or upper >= 5000:
        raise Rejected("receipt age")
    return Receipt(ch, count, raw, 2*(raw-200), upper, values.pressure_raw)

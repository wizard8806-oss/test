"""Diagnostic comparison of the two AI2 receipts in a simulated Stand block.

The caller supplies a test band in hundredths of a bar. Equal ticks constrain
PLC receipt times only. No sensor validation, source selection or actuation.
"""
from dataclasses import dataclass

from .stand_history import History
from .stand_pressure import _parse
from .zero_stream import Rejected


@dataclass(frozen=True)
class Comparison:
    first: int
    second: int
    oldest_upper_ms: int
    direction: int  # sign of first minus second outside the illustrative band
    repeated: bool


class PairMonitor:
    """One calibrated replay session. A missing pair never implies agreement."""

    def __init__(self, reference, *, convention, trust, now, band, spacing_ms):
        if type(band) is not int or band < 0 or type(spacing_ms) is not int or spacing_ms <= 0:
            raise ValueError("invalid laboratory limits")
        self._history = History(reference, convention=convention, trust=trust, now=now)
        self._previous, _ = _parse(reference, convention)
        self._band = band
        self._spacing = spacing_ms
        self._last = None

    def push(self, packet, *, now):
        try:
            update = self._history.push(packet, now=now)
        except Rejected:
            self._last = None
            raise
        old = self._previous
        block, _ = _parse(packet, old.convention)
        self._previous = block
        r = block.registers
        changes = tuple((n-p) & 65535 for n, p in zip(block.pressure_counts,
                                                       old.pressure_counts, strict=True))
        # General quality is a veto, never a certificate of both channels.
        # Invalid/one-sided events interrupt a trend. Idle frames do not
        # count as another comparison, even if the numbers still differ.
        if (r[2303] != 1 or r[2308] not in (1, 2) or r[2550] & (3 << 9)
                or ((block.revision - old.revision) & 0xffffffff) != 1):
            self._last = None
            return None
        if changes == (0, 0):
            return None
        a, b = update.analog
        if changes != (1, 1) or a is None or b is None or a.tick != b.tick:
            self._last = None
            return None
        first, second = a.receipt.hundredths_bar, b.receipt.hundredths_bar
        delta = first - second
        direction = (delta > self._band) - (delta < -self._band)
        repeated = False
        if direction and self._last is not None:
            previous, when, tick = self._last
            distance = (a.tick - tick) & 65535
            repeated = (previous == direction and 0 < now-when <= self._spacing
                        and 0 < distance*1000 <= self._spacing)
        self._last = (direction, now, a.tick) if direction else None
        return Comparison(first, second, max(a.receipt.upper_ms, b.receipt.upper_ms),
                          direction, repeated)

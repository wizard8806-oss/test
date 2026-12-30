"""Clock experiments in integer milliseconds. No transport or clock access.

S and R are on one monotonic PC timeline anchored to UTC. T is the PLC
calendar converted to the same time zone and rounded down to a whole second.
An epoch must cover BOTH clocks, including the interval back to capture.
"""
from dataclasses import dataclass

from .station_rtc import Rejected


PPM = 1_000_000


@dataclass(frozen=True)
class Probe:
    sent: int
    received: int
    stamp: int
    epoch: int
    paired: bool = False  # independent evidence, never inferred from elapsed time

    def __post_init__(self):
        if (any(type(x) is not int for x in
                (self.sent, self.received, self.stamp, self.epoch))
                or self.sent > self.received or self.stamp % 1000):
            raise Rejected("invalid timing")


def _check(rows, ppm):
    if not rows or type(ppm) is not int or not 0 <= ppm < PPM:
        raise Rejected("missing reference or drift bound")
    for a, b in zip(rows, rows[1:]):
        if a.epoch != b.epoch or b.sent < a.received:
            raise Rejected("clock epoch or order")


@dataclass(frozen=True)
class Offset:
    """Inclusive PLC minus PC bounds at the final receive instant."""
    lower: int
    upper: int
    at: int
    epoch: int

    @property
    def midpoint(self):
        return (self.lower + self.upper) // 2

    @property
    def radius(self):
        return self.upper - self.midpoint


def estimate(probes, *, preparation_ms, drift_ppm):
    """Intersect independent calibration reads, never the data being judged.

    Each capture C must be in [S - preparation_ms, R]. Include any age of
    the PLC's RTC mirror here. No implied bound for an unverified queue.
    """
    rows = tuple(probes)
    _check(rows, drift_ppm)
    if type(preparation_ms) is not int or preparation_ms < 0:
        raise Rejected("unknown snapshot age")
    end = rows[-1].received
    limits = []
    for row in rows:
        if row.paired is not True:
            raise Rejected("unverified response")
        earliest = row.sent - preparation_ms
        # Move the allowed offset at capture to the final receive time.
        drift = ((end - earliest) * drift_ppm + PPM - 1) // PPM
        low = row.stamp - row.received - drift
        high = row.stamp + 999 - earliest + drift
        limits.append((low, high))
    lower = max(low for low, _ in limits)
    upper = min(high for _, high in limits)
    if lower > upper:
        raise Rejected("inconsistent clocks or delays")
    return Offset(lower, upper, end, rows[-1].epoch)


def minimum_age_ms(earlier, current, *, drift_ppm):
    """One-sided warning only. No known capture age or request pairing.

    Require authentic stamps from the same continuous PLC clock. At the
    earlier receive time the PLC clock was at least the earlier stamp.
    Advance at the slowest rate, then convert the minimum PLC elapsed time
    since the new capture to PC milliseconds at the fastest possible rate.
    A zero result says nothing about freshness.
    """
    _check((earlier, current), drift_ppm)
    elapsed = current.received - earlier.received
    gap = (earlier.stamp - (current.stamp + 999)) * PPM
    gap += elapsed * (PPM - drift_ppm)
    return max(0, gap // (PPM + drift_ppm))

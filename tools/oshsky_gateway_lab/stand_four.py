"""Offline four-input diagnostic, with an artificial per-drive receipt clock.

Feed one complete polling round, in drive order, for one simulated session.
Discard the observer on any session/clock change. No output controls the PLC
or changes the selected pressure. A candidate is an outlying *channel* only.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Input:
    raw: int
    sequence: int
    tick: int
    good: bool


@dataclass(frozen=True)
class Result:
    state: str
    candidate: int | None = None
    direction: int = 0
    streak: int = 0


def split(values, *, spread, gap):
    """Identify a unique isolated high or low reading, in hundredths of a bar."""
    ordered = sorted((v, i) for i, v in enumerate(values, 1))
    (a, low), (b, _), (c, _), (d, high) = ordered
    if d-a <= spread:
        return "close", None, 0, None
    if d-b <= spread and b-a > gap:
        return "isolated", low, -1, c
    if c-a <= spread and d-c > gap:
        return "isolated", high, 1, b
    return "ambiguous", None, 0, None


class Observer:
    """Lab rule. Require fresh, nearby receptions and a stable peer group.

    Values of spread and gap include both sensor errors and quantisation.
    The caller chooses them for the experiment. These are not field limits.
    """

    def __init__(self, *, spread, gap):
        if type(spread) is not int or type(gap) is not int or not 0 <= spread <= gap:
            raise ValueError("test limits")
        self.spread, self.gap = spread, gap
        self._last = None
        self._blocked = False
        self._reset()

    def _reset(self):
        self._key = None
        self._centres = []

    def _skip(self, reason):
        self._reset()
        return Result(reason)

    def push(self, inputs, *, round_id, now_ms):
        # Receipt ticks are seconds of the same unwrapped virtual clock.
        # The start of a tick gives the oldest possible receipt time.
        if self._blocked:
            return self._skip("new session required")
        if (type(now_ms) is not int or type(round_id) is not int or now_ms < 0
                or round_id < 0 or len(inputs) != 4
                or any(type(x) is not Input or type(x.tick) is not int or x.tick < 0
                       or type(x.sequence) is not int or not 0 <= x.sequence < 65536
                       or type(x.raw) is not int for x in inputs)):
            return self._skip("invalid round")
        previous = self._last
        if previous:
            number, at, old = previous
            if round_id <= number or now_ms <= at:
                return self._skip("late round")
            if any(x.tick < y.tick or ((x.sequence-y.sequence) & 65535) >= 32768
                   for x, y in zip(inputs, old, strict=True)):
                self._blocked = True
                return self._skip("new session required")
        self._last = round_id, now_ms, tuple(inputs)
        if not previous:
            return self._skip("baseline")
        if round_id != number+1 or now_ms-at >= 5000:
            return self._skip("gap")
        if any(x.good is not True or not 200 <= x.raw <= 1000 for x in inputs):
            return self._skip("unavailable")
        if any(((x.sequence-y.sequence) & 65535) != 1 or x.tick <= y.tick
               for x, y in zip(inputs, old, strict=True)):
            return self._skip("not renewed")
        ticks = [x.tick for x in inputs]
        if (now_ms - min(ticks)*1000 >= 5000 or max(ticks)*1000 > now_ms
                or min(ticks)*1000+999 <= at
                or ticks != sorted(ticks) or max(ticks)-min(ticks) > 1):
            return self._skip("timing")
        values = [2*(x.raw-200) for x in inputs]
        state, channel, sign, centre = split(values, spread=self.spread, gap=self.gap)
        if channel is None:
            return self._skip(state)
        if self._key != (channel, sign):
            self._reset()
        self._key = channel, sign
        self._centres.append(centre)
        self._centres = self._centres[-3:]
        while max(self._centres)-min(self._centres) > self.spread:
            self._centres.pop(0)
        n = len(self._centres)
        if n < 3:
            return Result("watch", streak=n)
        return Result("outlier", channel, sign, n)

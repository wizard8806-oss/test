"""Stand replay only. No communication, persistence or operating settings.

Construct a new History for each independently trusted route, boot and clock
calibration. Never transfer it across a disconnect. Histories record observed
PLC receipts, including unselected inputs. Only Update.selected is a newly
qualified PLC receipt for the selected source, once per event. No implied hold
or proof of a fresh physical conversion.
"""
from collections import deque
from dataclasses import dataclass, replace

from .stand_block import admit
from .stand_pressure import Receipt, _parse
from .station_rtc import Sample, Trust
from .zero_stream import Rejected


@dataclass(frozen=True)
class Analog:
    revision: int
    tick: int
    seen_ms: int
    receipt: Receipt


@dataclass(frozen=True)
class Main:
    revision: int
    count: int
    tick: int
    hz_tenths: int | None
    fault: int


@dataclass(frozen=True)
class Update:
    analog: tuple[Analog | None, ...]
    main: tuple[Main | None, ...]
    selected: Receipt | None
    deferred: bool


class History:
    """Bounded diagnostic journals. A baseline never produces an event.

    A rollback or conflicting sample locks the affected channel until a
    new independently established baseline. Link losses alone do not.
    """

    def __init__(self, reference, *, convention, trust, now):
        self._block, self._samples = _parse(reference, convention)
        if type(trust) is not Trust or type(trust.boot) is not int:
            raise Rejected("clock reference")
        trust.age(Sample((0, 0, 0, self._block.epoch), self._block.stamp), now)
        self._trust = trust
        self._now = now
        self._pending = None
        self._invalid = False
        self._blocked = set()
        self._main_blocked = set()
        self.analog = tuple(deque(maxlen=128) for _ in range(2))
        self.main = tuple(deque(maxlen=128) for _ in range(4))

    def _new_analog(self, i, block, samples, values, now):
        old = self._block
        count = block.pressure_counts[i]
        delta = (count - old.pressure_counts[i]) & 65535
        raw, tick = samples[i]
        if delta >= 32768 or (not delta and samples[i] != self._samples[i]):
            # A counter rollback or conflicting payload cannot become a
            # new baseline and then make a replay look like an increment.
            self._blocked.add(i)
        if (not delta or i in self._blocked or not 200 <= raw <= 1000
                or values.alarms & (1 << (9+i))):
            return None
        current = block.registers[3611]
        lag = (current - tick) & 65535
        span = (current - old.registers[3611]) & 65535
        age = lag*1000 + 999 + values.age_ms[1]
        if lag > span or age >= 5000:
            return None
        event = Analog(block.revision, tick, now, Receipt(
            i+1, count, raw, 2*(raw-200), age, values.pressure_raw))
        self.analog[i].append(event)
        return event

    def _select(self, block, samples, values, analog, now):
        pending, self._pending = self._pending, None
        ch = values.pressure_channel_raw
        if ch not in (1, 2) or values.pressure_quality_raw != 1:
            return None, False
        i = ch - 1
        if i in self._blocked or values.alarms & (1 << (9+i)):
            return None, False
        old = self._block.registers
        stable = (old[2308] == ch and old[2303] == 1
                  and not (old[2550] & (1 << (9+i))))
        if not stable:
            # Do not promote an unselected sample from the journal. A new
            # receipt on the changeover itself may be verified one tick later.
            if old[2308] != ch and ((block.revision - self._block.revision) & 0xffffffff) == 1:
                self._pending = analog[i]
            return None, False
        if analog[i] is not None:
            return analog[i].receipt, False
        if pending is None or ((block.revision - pending.revision) & 0xffffffff) != 1:
            return None, False
        last = pending.receipt
        if (ch != last.channel or block.pressure_counts[i] != last.count
                or samples[i] != (last.raw, pending.tick)
                or values.pressure_raw != last.hundredths_bar):
            return None, False
        # Both the receipt tick and elapsed monotonic time impose a bound.
        # Never re-date a stored value at the time it becomes displayable.
        lag = (block.registers[3611] - pending.tick) & 65535
        age = max(last.upper_ms + now - pending.seen_ms,
                  lag*1000 + 999 + values.age_ms[1])
        if age >= 5000:
            return None, False
        return replace(last, upper_ms=age, panel_raw=values.pressure_raw), True

    def push(self, data, *, now):
        if self._invalid or type(now) is not int or now < self._now:
            self._invalid = True
            raise Rejected("session")
        self._now = now
        try:
            block, samples = _parse(data, self._block.convention)
            if block.epoch != self._block.epoch:
                self._invalid = True
                raise Rejected("boot changed")
            values = admit(block, self._block, trust=self._trust, now=now)
        except Rejected:
            self._pending = None
            raise
        analog = tuple(self._new_analog(i, block, samples, values, now) for i in range(2))
        selected, deferred = self._select(block, samples, values, analog, now)
        main = [None]*4
        r, prior = block.registers, self._block.registers
        for i, fault in enumerate(values.faults):
            if ((r[3624+i] - prior[3624+i]) & 65535) >= 32768:
                self._main_blocked.add(i)
            if (fault is not None and i not in self._main_blocked
                    and not (values.alarms & (1 << (9+i)))):
                main[i] = Main(block.revision, r[3624+i], r[3620+i], values.hz_tenths[i], fault)
                self.main[i].append(main[i])
        self._block, self._samples = block, samples
        return Update(analog, tuple(main), selected, deferred)

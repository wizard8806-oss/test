"""In-memory replay of a single outstanding 80-word FC03. No device I/O.

Each Session models a newly identified route, with independently bounded time.
Discard the session on link loss. Its start is a lower bound for publications
and PLC receipts, not a transaction identifier or a sensor conversion time.
"""
from dataclasses import dataclass, replace
from struct import pack

from . import stand_crc, stand_joint
from .drain_trials import framed
from .station_rtc import Sample
from .zero_stream import ReadStream, Rejected

QUERY = framed(pack(">BBHH", 1, 3, 3000, 80))
PROFILE = stand_crc.Profile.CRC16


@dataclass(frozen=True)
class Event:
    status: str
    values: stand_joint.Values | None = None


class Session:
    def __init__(self, opened, trust, convention):
        self.stream = ReadStream()
        self.stream.tick(opened)
        self.opened = opened
        self.trust = trust
        self.convention = convention
        self.previous = None

    def close(self):
        self.stream.retire()
        self.previous = None

    def tick(self, now):
        try:
            self.stream.tick(now)
        except Rejected:
            self.close()
            raise

    def request(self, now):
        try:
            return self.stream.request(QUERY, now)
        except Rejected:
            self.close()
            raise

    def feed(self, now, data):
        """Only 'update' may expose values. Do not refresh on a duplicate."""
        try:
            frame = self.stream.reply(data, now)
            if frame is None:
                return Event("partial")
            block = stand_joint.decode(stand_crc.checked(frame, PROFILE),
                                       convention=self.convention)
            stamp = Sample((0, 0, 0, block.epoch), block.stamp)
            _, upper = self.trust.age(stamp, now)
            if upper >= now - self.opened:
                if self.previous is None:
                    return Event("before reference")
                raise Rejected("session boundary")
            if frame == self.previous:
                return Event("repeat")
            if self.previous is None:
                self.previous = frame
                return Event("reference")
            values = stand_crc.receive(frame, self.previous, profile=PROFILE,
                                       convention=self.convention, trust=self.trust, now=now)
            self.previous = frame
            return Event("update", self._after_open(values, block, now))
        except Rejected:
            self.close()
            raise

    def _after_open(self, values, block, now):
        # The AI2 and main rows have different counters and tick origins.
        duration = now - self.opened
        pressure = tuple(r if r and r.upper_ms < duration else None for r in values.pressure)
        r = block.registers
        main_age = [values.age_ms[1] + 1000*((r[3611] - r[3620+i]) & 65535) + 999
                    for i in range(4)]

        def recent(fields):
            return tuple(v if age < duration else None
                         for v, age in zip(fields, main_age, strict=True))

        return replace(values, pressure=pressure, hz_tenths=recent(values.hz_tenths),
                       states=recent(values.states), faults=recent(values.faults))

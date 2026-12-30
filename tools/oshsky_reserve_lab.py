"""Deterministic in-memory driver for the reserve reader. No host, port or live mode."""
from datetime import datetime, timedelta
import json
import struct

from check_oshsky_pressure_pair import MemoryRTU, frame
from oshsky_reserve import PLAN, Reserve, Transient, Unsafe


class Exchange(MemoryRTU):
    def __init__(self, lab, session, address, count, attempt):
        super().__init__(lab.words())
        self.lab, self.session = lab, session
        self.block = address, count
        self.sent = self.started_rx = False
        self.attempt = attempt
        self.origin = None

    def sendall(self, request):
        self.lab.check(self.session)
        approved = frame(struct.pack(">BBHH", 1, 3, *self.block))
        if self.sent or request != approved or self.block not in PLAN:
            raise Unsafe("forbidden")
        self.sent = True
        super().sendall(request)
        # Only the synthetic producer can associate a reply when generating it.
        # The receiver never assigns this marker to an incoming frame.
        if self.lab.tagged is True:
            self.origin = self.attempt
        self.lab.requests += 1
        if self.lab.fault == "duplicate":
            self.pending += self.pending
        elif self.lab.fault == "bad_crc":
            self.pending = self.pending[:-1] + bytes([self.pending[-1] ^ 1])
        elif self.lab.fault == "late":
            # Valid CRC and the requested length, but the simulator knows the
            # response is from another transaction. No such bit exists in FC03.
            self.pending = frame(bytes([1, 3, self.block[1] * 2]) + bytes(self.block[1] * 2))
            self.origin = object()
        elif self.lab.fault == "zero":
            self.pending = b"\x00"

    def recv(self, n):
        lab = self.lab
        if self.sent and not self.started_rx:
            lab.time += lab.latency
            self.started_rx = True
            if lab.fault == "drop":
                raise ConnectionResetError
            if lab.fault == "timeout":
                lab.time += 5000
                raise TimeoutError
            if lab.fault == "change":
                lab.epoch += 1
            if lab.fault == "compete":
                lab.exclusive = False
        self.lab.check(self.session)
        # Fragment at arbitrary points, including within the two-byte CRC.
        return super().recv(n)


class Lab:
    """Artificial truth for the tests, never inferred from an RTU response."""
    def __init__(self, *, tagged=False):
        self.tagged = tagged
        self.time = self.requests = self.opens = self.closes = 0
        self.latency = 310
        self.session = self.exchange = None
        self.epoch = 1
        self.bound = self.exclusive = self.authorized = self.publisher = True
        self.online = self.release_ok = self.clear = True
        self.service_age = self.published_age = self.status_age = 0
        self.fault = None
        self.overrides = {}

    def now(self):
        return self.time

    def words(self):
        return {2302: 272, 2303: 1, 2308: 1, 2329: 27110, 2554: 32,
                2840: (65500 + self.time // 1000) % 65536,
                2501: 251, 2511: 2, **self.overrides}

    def check(self, session):
        if self.tagged is not True:
            raise Unsafe("origin_unavailable")
        if not (self.bound and self.authorized and self.publisher and self.exclusive):
            raise Unsafe("ownership")
        if self.session != session or (session is not None and self.started != self.epoch):
            raise Unsafe("identity")
        if not self.online:
            raise Transient("main")
        if not self.clear:
            raise Transient("unconfirmed_source")
        ages = self.service_age, self.published_age, self.status_age
        if (any(type(age) is not int for age in ages)
                or not self.service_age >= self.published_age >= self.status_age >= 0):
            raise Unsafe("service_times")
        return self.service_age <= 12000 and self.published_age <= 11000

    def acquire(self):
        self.check(None)
        self.opens += 1
        self.session = self.opens
        self.started = self.epoch
        return self.session

    def release(self, session):
        if self.session != session or not self.release_ok:
            return False
        self.closes += 1
        self.session = self.exchange = None
        return True

    def stream(self, session, address, count, attempt):
        self.check(session)
        self.exchange = Exchange(self, session, address, count, attempt)
        return self.exchange

    def reply_origin(self, session):
        self.check(session)
        if self.exchange.session != session or self.exchange.pending:
            return None
        return self.exchange.origin


def run(hours=48, *, interruptions=True):
    """UTC fixture starts at 21:50, goes through 22:00 and two midnights."""
    start = datetime(2026, 12, 30, 21, 50)
    limit = hours * 3600_000
    bus = Lab(tagged=True)
    reader = Reserve(bus)
    incidents = [(3600, "drop"), (10800, "timeout"), (14400, "bad_crc"),
                 (18000, "late"), (25200, "duplicate")] if interruptions else []
    failures = []
    outage_start, outage_end = 6 * 3600_000, 6 * 3600_000 + 1200_000
    while bus.time < limit:
        now = bus.time
        bus.fault = None
        if interruptions:
            if 1800_000 <= now < 1920_000:
                bus.service_age = 12147 + now - 1800_000
                bus.published_age = bus.service_age - 5000
                bus.status_age = bus.service_age - 5867
            else:
                bus.service_age = bus.published_age = bus.status_age = 0
            bus.online = not outage_start <= now < outage_end
            if incidents and now >= incidents[0][0] * 1000:
                bus.fault = incidents.pop(0)[1]
        before = reader.state
        delay = reader.step()
        if delay is None:
            raise RuntimeError(reader.reason)
        value = reader.current()
        if value is None and before == "reading":
            failures.append(dict(reason=reader.reason, lost_ms=bus.time))
        if value is not None:
            if (not bus.online or value.pressure_cbar != 272 or value.hz2_tenths != 251
                    or value.channel != 1 or not 0 <= bus.time - value.pressure_ms < 15000):
                raise AssertionError("invalid publication")
            if failures and "confirmed_ms" not in failures[-1]:
                failures[-1]["confirmed_ms"] = bus.time
        bus.time += delay
    ready = reader.current() is not None
    reader.stop()
    if bus.session is not None or bus.opens != bus.closes or not ready:
        raise AssertionError("incomplete replay")
    return dict(start=start.isoformat(), end=(start + timedelta(milliseconds=limit)).isoformat(),
                virtual_hours=hours, requests=bus.requests, closes=bus.closes,
                stats=dict(reader.stats), interruptions=failures)


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))

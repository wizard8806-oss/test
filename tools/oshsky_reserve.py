"""Offline FC03 reserve reader for the Oshsky lab. No live transport or start command.

The simulator supplies a monotonic clock, a checked read stream and independent
proofs of session identity and response origin. Raw Modbus RTU cannot supply
these proofs. A reconnect, a CRC or a period of silence is not a proof.
"""
from collections import Counter, deque
from dataclasses import dataclass
from typing import Protocol

from check_oshsky_pressure_pair import blocks
from oshsky_modbus_readonly import FRESHNESS_SECONDS, ProtocolError, fc03


PLAN = blocks({})  # Hash-checked V4 binding, no caller-selected start/count.
FRESH_MS = FRESHNESS_SECONDS * 1000
DEADLINE_MS = 5000
RETRY_MS = (10_000, 20_000, 40_000, 60_000)


class Unsafe(Exception):
    """The supervisor must explicitly re-authorize a new run."""


class Transient(Exception):
    """Only recover via closure and a freshly verified session."""


class Source(Protocol):
    def now(self) -> int: ...
    def check(self, session: int | None) -> bool:
        """Require route, ownership, publisher and origin support. Return SERVICE timeliness."""
        ...
    def acquire(self) -> int:
        """Atomically recheck admission and return a unique session generation."""
        ...
    def release(self, session: int) -> bool: ...
    def stream(self, session: int, address: int, count: int, attempt: object):
        """One guarded in-memory exchange. Check throughout receive and on send."""
        ...
    def reply_origin(self, session: int) -> object | None:
        """Return the simulator's original attempt, or None for unknown or extra input."""
        ...


@dataclass(frozen=True)
class Reading:
    counter: int
    counter_ms: int
    pressure_cbar: int | None
    pressure_ms: int
    channel: int | None
    hz2_tenths: int | None
    hz2_ms: int


class Reserve:
    """A single driver calls step() and waits the returned milliseconds.

    Use current() for display. No queue of previous readings. Loss of
    exclusivity or failure to confirm closure latches a stop.
    """
    def __init__(self, source: Source):
        self.source = source
        self.state = "starting"
        self.reason = ""
        self.session = None
        self.last_session = None
        self.service_fresh = False
        self._last_time = self.due = source.now()
        self.failures = 0
        self.stats = Counter()
        self.events = deque(maxlen=64)
        self._clear()

    def _clear(self):
        self._value = None
        self._previous = None
        self._words = {}
        self._times = {}
        self._index = 0
        self._pressure_bad = self._hz_bad = False

    def _clock(self):
        now = self.source.now()
        if type(now) is not int or now < self._last_time:
            raise Unsafe("clock")
        self._last_time = now
        return now

    def _check(self):
        if self.state in ("held", "stopped"):
            raise Unsafe("inactive")
        fresh = self.source.check(self.session)
        if self.state in ("held", "stopped"):
            raise Unsafe("inactive")
        if type(fresh) is not bool:
            raise Unsafe("service_unknown")
        self.service_fresh = fresh
        if not self.service_fresh and self.state != "reading":
            raise Transient("service_start")
        now = self._clock()
        if self._previous and now - self._previous[1] >= FRESH_MS:
            raise Transient("counter_expired")
        return now

    def _release(self, session):
        try:
            if self.source.release(session) is True:
                return
        except Exception:
            pass
        self.state, self.reason = "held", "release_unconfirmed"
        self.stats[self.reason] += 1
        self.events.append((self.source.now(), self.state, self.reason))

    def _end(self, state, reason):
        if self.state in ("held", "stopped"):
            return
        self._clear()
        session, self.session = self.session, None
        self.state, self.reason = state, reason
        self.service_fresh = False
        if session is not None:
            self._release(session)
            if self.state != state or self.reason != reason:
                return
        if state == "waiting":
            pause = RETRY_MS[min(self.failures, len(RETRY_MS) - 1)]
            self.failures = min(self.failures + 1, len(RETRY_MS))
            self.due = self.source.now() + pause
        self.stats[reason] += 1
        self.events.append((self.source.now(), state, reason))

    def stop(self):
        self._end("stopped", "operator_stop")

    def current(self):
        """Return only fresh, quality-checked values, never extend a sample's age."""
        if self._value is None:
            return None
        try:
            now = self._check()
        except (Unsafe, Transient, OSError) as exc:
            self._fault(exc)
            return None
        except Exception:
            self._end("held", "internal")
            raise
        v = self._value
        pressure = not self._pressure_bad and now - v.pressure_ms < FRESH_MS
        hz = not self._hz_bad and now - v.hz2_ms < FRESH_MS
        return Reading(v.counter, v.counter_ms, v.pressure_cbar if pressure else None,
                       v.pressure_ms, v.channel if pressure else None,
                       v.hz2_tenths if hz else None, v.hz2_ms)

    def _accept(self, address, values, at):
        self._times[address] = at
        self._words.update(enumerate(values, address))
        w = self._words
        if (address == 2329 and w[2329] != 27110) or (address == 2550 and w[2554] != 32):
            raise Unsafe("map")
        if address == 2300 and not self._pressure_ok(w):
            self._pressure_bad = True
        if address == 2498 and not self._hz_ok(w):
            self._hz_bad = True
        if address == 2840 and self._previous:
            old, before = self._previous
            if not (0 < at - before < FRESH_MS and
                    1 <= (w[2840] - old) % 65536 <= FRESHNESS_SECONDS + 1):
                raise Transient("counter")
        self._index += 1
        if self._index != len(PLAN):
            return
        now = self._check()
        if now - min(self._times.values()) >= FRESH_MS:
            raise Transient("cycle_expired")
        counter, stamp = w[2840], self._times[2840]
        if self._previous:
            if counter < self._previous[0]:
                self.stats["wraps"] += 1
            pressure = self._pressure_ok(w)
            self._pressure_bad, self._hz_bad = not pressure, not self._hz_ok(w)
            self._value = Reading(counter, stamp, w[2302] if pressure else None,
                                  self._times[2300], w[2308] if pressure else None,
                                  w[2501] if not self._hz_bad else None, self._times[2498])
            if self.state != "reading":
                self.events.append((now, "reading", "confirmed"))
                self.stats["confirmed_sessions"] += 1
            self.state, self.reason, self.failures = "reading", "", 0
            self.stats["published"] += 1
            if not self.service_fresh:
                self.stats["late_service_cycles"] += 1
        self.stats["cycles"] += 1
        self._previous = counter, stamp
        self._words.clear()
        self._times.clear()
        self._index = 0

    @staticmethod
    def _pressure_ok(words):
        return words[2303] == 1 and words[2308] in (1, 2) and words[2302] <= 1600

    @staticmethod
    def _hz_ok(words):
        hz, quality = words[2501], words[2511]
        return (quality == 1 and hz == 0) or (quality == 2 and 1 <= hz <= 5990)

    def _fault(self, exc):
        if isinstance(exc, Unsafe):
            self._end("held", str(exc))
        else:
            code = (str(exc) if isinstance(exc, Transient) else
                    "timeout" if isinstance(exc, TimeoutError) else
                    "frame" if isinstance(exc, ProtocolError) else "transport")
            self._end("waiting", code)

    def _begin_read(self):
        """Only the offline drivers split a read across simulated events."""
        self._check()
        if self.session is None:
            acquired = self.source.acquire()
            if self.state in ("held", "stopped"):
                self._release(acquired)
                return None
            self.session = acquired
            if type(self.session) is not int or (self.last_session is not None and
                                                 self.session <= self.last_session):
                raise Unsafe("session_reused")
            self.last_session = self.session
            self.state, self.reason = "priming", ""
            self.stats["sessions"] += 1
        address, count = PLAN[self._index]
        # Out-of-band lab identity. Never append bytes to an RTU frame or
        # infer an identity at receipt from the most recent request.
        attempt = object()
        stream = self.source.stream(self.session, address, count, attempt)
        sent = self._check()
        return stream, attempt, sent, address, count

    def _complete_read(self, attempt, sent, address, values):
        received = self._clock()
        if self.state in ("held", "stopped"):
            return None
        if self.source.reply_origin(self.session) is not attempt:
            raise Transient("ambiguous")
        if self._check() - sent >= DEADLINE_MS:
            raise TimeoutError
        self._accept(address, values, received)
        self.stats["responses"] += 1
        self.due = sent + 400  # Lab minimum spacing, independent of the calendar.

    def step(self):
        """Run at most one fixed FC03 read. None means the driver must exit."""
        if self.state in ("held", "stopped"):
            return None
        try:
            now = self._clock()
            if now < self.due:
                return self.due - now
            opened = self._begin_read()
            if opened is None:
                return None
            stream, attempt, sent, address, count = opened
            values = fc03(stream, "rtu-over-tcp", 1, address, count, timeout=DEADLINE_MS / 1000)
            self._complete_read(attempt, sent, address, values)
        except (Transient, Unsafe, OSError, ProtocolError) as exc:
            self._fault(exc)
        except Exception:
            self._end("held", "internal")
            raise
        if self.state in ("held", "stopped"):
            return None
        return max(0, self.due - self.source.now())

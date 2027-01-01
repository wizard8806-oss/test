"""One owner and two independent FC03 readers on a virtual event clock.

In-memory fixtures only. In particular, proof of reply origin, observations
of ownership and fresh route confirmations are NOT available from raw RTU.
There is no socket, host, port, daemon, schedule, or equipment mode here.
"""
from datetime import datetime, timedelta
import json
import struct

from check_oshsky_pressure_pair import MemoryRTU, frame
from oshsky_modbus_readonly import ProtocolError, fc03
from oshsky_reserve import DEADLINE_MS, Reserve, Transient, Unsafe
from oshsky_reserve_lab import Exchange, Lab


OSH, STAND = ROUTES = ("oshsky", "stand")
BINDINGS = (OSH, STAND, "unused_a", "unused_b")
PRESSURE = {OSH: 272, STAND: 104}


class Pending(Exchange):
    """One simulated request. Keep the original reply marker across delays."""
    def issue(self):
        lab = self.lab
        if type(lab.latency) is not int or lab.latency < 0:
            raise Unsafe("latency")
        self.request = frame(struct.pack(">BBHH", 1, 3, *self.block))
        self.when = lab.now()
        self.failure = lab.fault
        if self.failure not in (None, "duplicate", "bad_crc", "late", "zero", "drop",
                                "timeout", "change", "compete"):
            raise Unsafe("unknown_injection")
        wait = DEADLINE_MS if self.failure == "timeout" else min(lab.latency, DEADLINE_MS)
        self.ready = self.when + wait
        super().sendall(self.request)  # Exchange checks the fixed V4 plan and FC03.
        self.data = self.pending
        # The producer retains exactly what it associated with this attempt.
        # A copied tag must not certify a replacement payload in the fixture.
        self._issued = self.data, self.origin

    def decode(self):
        self.lab.check(self.session)
        if self.failure in ("change", "compete"):
            raise Unsafe(self.failure)
        if self.lab.now() - self.when >= DEADLINE_MS:
            raise TimeoutError
        if self.failure == "drop":
            raise ConnectionResetError
        # Replay the buffered response through the ordinary fragmented FC03
        # decoder. Its send hook only compares bytes, it never emits a request.
        self.pending = self.data
        values = fc03(self, "rtu-over-tcp", 1, *self.block)
        data, origin = self._issued
        if self.data != data or self.origin is not origin:
            raise Transient("ambiguous")
        return values

    def sendall(self, request):
        if not self.sent or request != self.request or self.started_rx:
            raise Unsafe("replay_request")
        self.started_rx = True

    def recv(self, n):
        return MemoryRTU.recv(self, n)


class Link(Lab):
    def __init__(self, route, owner, tagged):
        super().__init__(tagged=tagged)
        self.route, self.owner = route, owner
        self.proof = None
        self.overrides = {2302: PRESSURE[route]}

    def words(self):
        words = super().words()
        if self.route == STAND and 2840 not in self.overrides:
            words[2840] = (words[2840] + 3600) % 65536
        return words

    def verified(self, route, owner, epoch, main, session):
        if (self.route != route or self.owner is not owner or self.online is not main
                or type(self.epoch) is not int or self.epoch != epoch
                or type(self.clear) is not bool or self.tagged is not True
                or self.bound is not True or self.exclusive is not True
                or self.authorized is not True or self.publisher is not True):
            return False
        if session is None:
            return self.session is None and self.proof is None
        # A truth value is not a valid session number, even though True == 1.
        return (self.clear and type(session) is int and type(self.session) is int
                and self.session == session and type(self.started) is int and self.started == epoch
                and self.proof == (owner, route, session) and type(self.proof[2]) is int)

    def acquire(self):
        session = super().acquire()
        self.proof = (self.owner, self.route, session)
        return session

    def release(self, session):
        if not super().release(session):
            return False
        self.proof = None
        return True

    def stream(self, session, address, count, attempt):
        self.check(session)
        self.exchange = Pending(self, session, address, count, attempt)
        return self.exchange


class Branch(Reserve):
    """Split the existing single-reader transaction at the virtual wait."""
    last_publication = None

    def _clear(self):
        self.pending = self.expected = None
        super()._clear()

    def _accept(self, address, values, at):
        # The synthetic PLC sampled at issue. A slow reply must not make its
        # payload look younger. The regular reader checks the receipt deadline.
        before = self.stats["published"]
        super()._accept(address, values, self.expected[1])
        if self.stats["published"] != before:
            self.last_publication = at

    def event(self):
        try:
            if self.pending is None:
                opened = self._begin_read()
                if not opened:
                    return
                stream, attempt, sent, address, count = opened
                self.expected = attempt, sent, address, count
                stream.issue()
                self.pending = stream
                self.due = stream.ready
            else:
                p = self.pending
                attempt, sent, address, count = self.expected
                if p is not self.source.exchange or p.block != (address, count) or p.when != sent:
                    raise Unsafe("request_changed")
                values = p.decode()
                self._complete_read(attempt, sent, address, values)
                self.pending = self.expected = None
                self.due = max(self.due, self.source.now())
        except (Transient, Unsafe, OSError, ProtocolError) as exc:
            self._fault(exc)


class Pair:
    """Deterministic, single-threaded simulation with independent due times.

    The two Link fixtures represent separate trusted inputs. Their freshness
    is independent. A fresh Oshsky SERVICE never admits the stand.
    """
    link_type = Link

    def __init__(self, *, tagged=False):
        self.now = 0
        self.owner = object()
        self.bindings = BINDINGS
        self.foreign_clients = ()
        self.main = True
        self.reason = ""
        self.links = {route: self.link_type(route, self.owner, tagged) for route in ROUTES}
        self.epochs = {r: link.epoch for r, link in self.links.items()}
        self.readers = {r: Branch(link) for r, link in self.links.items()}

    def _halt(self, reason):
        if self.reason:
            return
        self.reason = reason
        for reader in self.readers.values():
            reader._end("stopped" if reason == "operator_stop" else "held", reason)
        if any(r.reason == "release_unconfirmed" for r in self.readers.values()):
            self.reason = "release_unconfirmed"

    def stop(self):
        self._halt("operator_stop")

    def _guard(self):
        if self.reason:
            return False
        if type(self.main) is not bool or self.bindings != BINDINGS or self.foreign_clients != ():
            self._halt("gateway_changed")
            return False
        for route, reader in self.readers.items():
            link = self.links[route]
            if reader.state in ("held", "stopped"):
                self._halt(reader.reason)
                return False
            if reader.source is not link or not link.verified(
                    route, self.owner, self.epochs[route], self.main, reader.session):
                self._halt("unverified_identity")
                return False
        return True

    def set_main(self, online):
        """Loss discards both in-flight cycles and revokes both route proofs."""
        if type(online) is not bool:
            raise ValueError("main")
        if not self._guard() or online == self.main:
            return
        self.main = online
        for link in self.links.values():
            link.online = online
            link.clear = False
        if not online:
            for reader in self.readers.values():
                reader._fault(Transient("main"))
        self._guard()

    def confirm(self, route):
        """Simulate a new independent route confirmation after MAIN returns."""
        if self._guard() and self.main:
            self.links[route].clear = True

    def _time(self, ms):
        self.now = ms
        for link in self.links.values():
            link.time = ms

    def advance(self, ms):
        if type(ms) is not int or ms < 0:
            raise ValueError("elapsed time")
        target = self.now + ms
        try:
            while self._guard():
                reader = min(self.readers.values(), key=lambda r: r.due)
                if reader.due > target:
                    break
                self._time(reader.due)
                reader.event()
            self._time(target)
        except Exception:
            self._halt("internal")
            raise

    def readings(self):
        if self._guard():
            result = {route: reader.current() for route, reader in self.readers.items()}
            if self._guard():
                return result
        return dict.fromkeys(ROUTES)


def run():
    """Replay two midnights, independent faults and an hour of MAIN loss."""
    start = datetime(2026, 12, 30, 21, 50)
    pair = Pair(tagged=True)
    previous = dict.fromkeys(ROUTES)
    gaps = dict.fromkeys(ROUTES, 0)
    loss = {}
    recoveries = []
    hour = 3_600_000
    events = {n * hour: (route, fault) for n, (route, fault) in enumerate(
        [(OSH, "timeout"), (STAND, "timeout"), (OSH, "late"),
         (STAND, "bad_crc"), (OSH, "duplicate"), (STAND, "zero")], 1)}
    outage = 10 * hour
    for t in range(0, 50 * hour, 1000):
        if t in events:
            route, fault = events[t]
            pair.links[route].fault = fault
        if t in (180_000, 300_000):
            pair.links[OSH].service_age = 13000 if t == 180_000 else 0
        if t == outage:
            pair.set_main(False)
            counts = [link.requests for link in pair.links.values()]
            if any(pair.readings().values()):
                raise AssertionError("display retained during MAIN loss")
        if t == outage + hour:
            if counts != [link.requests for link in pair.links.values()]:
                raise AssertionError("request without MAIN")
            pair.set_main(True)
            for route in ROUTES:
                pair.confirm(route)
        pair.advance(1000)
        if t in events:
            pair.links[events[t][0]].fault = None
        if pair.reason:
            raise AssertionError(pair.reason)
        for route, value in pair.readings().items():
            reader = pair.readers[route]
            if value is None:
                if previous[route] is not None and route not in loss:
                    stamp, _, reason = reader.events[-1]
                    loss[route] = (stamp, reason)
                continue
            if (not pair.main or value.pressure_cbar != PRESSURE[route]
                    or not 0 <= pair.now - value.pressure_ms < 15_000):
                raise AssertionError("stale or misrouted sample")
            at = reader.last_publication
            if route in loss:
                lost, reason = loss.pop(route)
                since = outage + hour if reason == "main" else lost
                recoveries.append((route, reason, at - since))
            elif previous[route] is not None:
                gaps[route] = max(gaps[route], at - previous[route])
            previous[route] = at
    expected = [(OSH, "timeout"), (STAND, "timeout"), (OSH, "ambiguous"),
                (STAND, "frame"), (OSH, "ambiguous"), (STAND, "frame"),
                (OSH, "main"), (STAND, "main")]
    if (loss or [(r, reason) for r, reason, ms in recoveries] != expected
            or any(gap != 7200 for gap in gaps.values())):
        raise AssertionError((loss, recoveries, gaps))
    pair.stop()
    if any(l.opens != l.closes or l.session is not None for l in pair.links.values()):
        raise AssertionError("incomplete close")
    return dict(start=start.isoformat(), end=(start + timedelta(hours=50)).isoformat(),
                max_healthy_gap_ms=gaps, recovery_ms=recoveries,
                stations={route: dict(reader.stats, requests=pair.links[route].requests)
                          for route, reader in pair.readers.items()})


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))

"""In-memory SERVICE delay experiment. No sockets, live inputs or dispatch entry point.

Only the sample, status, send, protective check and receive offsets around
request 85 are taken from the 30 Dec timeline. Frames, cycle schedule, PLC
values and the arrival of fresh SERVICE data are synthetic.
"""
from dataclasses import dataclass
import unittest
from unittest.mock import patch

from check_oshsky_pressure_pair import MemoryRTU, frame
from oshsky_modbus_readonly import FRESHNESS_SECONDS, ProtocolError, fc03


# Synthetic order, not a recovered trace. Put a 20-word read in slot five.
PLAN = ((2300, 9), (2329, 1), (2360, 1), (2550, 5), (2132, 20),
        (2498, 16), (2206, 2), (2884, 2), (2669, 1), (2840, 17))
FRESH_MS = FRESHNESS_SECONDS * 1000


@dataclass(frozen=True)
class Service:
    sample: int
    published: int
    status: int

    def stale(self, now):
        if not self.sample <= self.published <= self.status <= now:
            raise ValueError("inconsistent SERVICE times")
        return (now - self.sample > 12000 or now - self.published > 11000
                or now - self.status > 11000)


def service_at(now, recovery):
    # Zero is 11:44:38. Until recovery the same intact OK publication remains
    # readable. It is never considered evidence of a working PLC.
    if 5867 <= now < recovery:
        return Service(0, 5000, 5867)
    origin = recovery if now >= recovery else 0
    status = origin + ((now - origin) // 6000) * 6000
    return Service(status - 1000, status, status)


@dataclass
class Result:
    sent: int = 0
    received: int = 0
    cycles: int = 0
    confirmed: int = 0
    degraded: int = 0
    stale_since: int | None = None
    recovered: int | None = None
    max_pressure_age_at_release: int = 0
    max_pressure_age_before_replacement: int = 0
    pressure_hidden_ms: int = 0
    stop: str = ""


def replay(recovery=14000, *, split=True, fault="", delay=712, fault_at=12147,
           pressure_last=False):
    """Virtual clock in ms. Only a time-only failure can be isolated.

    Ownership, station identity and session continuity are assumed intact
    unless explicitly injected as failures. There is no second connection.
    """
    result = Result()
    previous = None
    last_complete = None
    last_pressure = None
    last_rx = -72068
    plan = list(PLAN)
    if pressure_last:
        # Keep the 20-word read at slot five. R2840 still closes the cycle.
        plan[0], plan[-2] = plan[-2], plan[0]

    def check(now):
        affected = now >= fault_at
        if affected and fault in {"lost_session", "second_reader", "service_error",
                                  "changed_publisher", "unreadable", "wrong_station"}:
            return fault
        if last_complete is not None and now - last_complete >= FRESH_MS:
            return "expired MAIN"
        stale = service_at(now, recovery).stale(now) or fault == "stale_start"
        if stale:
            if not split or not result.confirmed:
                return "stale SERVICE"
            if result.stale_since is None:
                result.stale_since = now
        elif result.stale_since is not None and result.recovered is None:
            result.recovered = now
        return ""

    class TimedBus(MemoryRTU):
        def sendall(self, request):
            super().sendall(request)
            result.sent += 1
            self.first_chunk = True

        def recv(self, n):
            # Inject a check during the wait, after the request has actually
            # reached the memory bus but before the parser gets any bytes.
            if self.first_chunk:
                self.first_chunk = False
                if incident and tx <= 12147 <= rx:
                    result.stop = check(12147)
                if not result.stop:
                    result.stop = "timeout" if rx - tx > 5000 else check(rx)
                if result.stop:
                    raise ProtocolError(result.stop)
            return super().recv(n)

    for cycle in range(24):
        start = -72067 + cycle * 10000
        # Cross uint16 rollover while communications are healthy.
        tick = (65505 + cycle * 10) % 65536
        values = {2840: tick, 2329: 27110, 2554: 32, 2302: 270, 2303: 1}
        if cycle == 8:
            if fault == "frozen":
                values[2840] = previous
            if fault == "reverse":
                values[2840] = (previous - 1) % 65536
            if fault == "map":
                values[2554] = 0
            if fault == "invalid_pressure":
                values[2303] = 0
        bus = TimedBus(values)
        words = {}
        pressure_at = None
        for slot, (address, count) in enumerate(plan):
            tx = max(start + 1000 * slot, last_rx + 1)
            result.stop = check(tx)
            if result.stop:
                return result
            incident = result.sent + 1 == 85
            rx = tx + (delay if incident else 300)
            if fault == "slow" and cycle == 8:
                rx = tx + 1800
            if incident:
                bad = frame(bytes([1, 3, 40]) + bytes(40))
                bus.late = {"crc": bad[:-1] + bytes([bad[-1] ^ 1]),
                            "single": b"\x00", "closed": b"",
                            "wrong_size": frame(bytes([1, 3, 2, 0, 1]))}.get(fault)
            try:
                parts = fc03(bus, "rtu-over-tcp", 1, address, count)
            except ProtocolError:
                result.stop = result.stop or "invalid response"
                return result
            words.update(enumerate(parts, address))
            if address <= 2302 < address + count:
                pressure_at = rx
            last_rx = rx
            result.received += 1
        if (words[2329] != 27110 or words[2554] != 32 or words[2303] != 1
                or pressure_at is None or rx - pressure_at > FRESH_MS):
            result.stop = "invalid PLC data"
            return result
        if previous is not None:
            if not 1 <= (words[2840] - previous) % 65536 <= 16:
                result.stop = "counter"
                return result
            result.confirmed += 1
            result.degraded += int(service_at(rx, recovery).stale(rx))
            # Publish only completed cycles. Never renew the pressure timestamp
            # using the time of a later register or the time of publication.
            result.max_pressure_age_at_release = max(
                result.max_pressure_age_at_release, rx - pressure_at)
            if last_pressure is not None:
                age = rx - last_pressure
                result.max_pressure_age_before_replacement = max(
                    result.max_pressure_age_before_replacement, age)
                result.pressure_hidden_ms += max(0, age - FRESH_MS)
            last_pressure = pressure_at
        result.cycles += 1
        previous, last_complete = words[2840], rx
    return result


class ServiceDelayTests(unittest.TestCase):
    def test_only_age_is_relaxed_and_only_after_startup(self):
        self.assertFalse(Service(0, 5000, 5867).stale(12000))
        self.assertTrue(Service(0, 5000, 5867).stale(12001))
        self.assertTrue(Service(0, 0, 500).stale(11001))
        with self.assertRaises(ValueError):
            Service(0, 5000, 5867).stale(5800)
        cold = replay(fault="stale_start")
        self.assertEqual((cold.sent, cold.stop), (0, "stale SERVICE"))

    def test_same_schedule_with_and_without_service_stall(self):
        # Recovery is the age (ms) of the previous SERVICE sample when the
        # next one is published, not a sleep added to every individual read.
        baseline = replay(11000, split=False)
        self.assertEqual(replay(11000), baseline)
        self.assertEqual((baseline.sent, baseline.confirmed), (240, 23))
        for age, degraded in [(13, 0), (14, 0), (15, 0), (30, 2), (60, 5), (120, 11)]:
            with self.subTest(seconds=age):
                strict = replay(age * 1000, split=False)
                self.assertEqual((strict.sent, strict.received, strict.cycles, strict.stop),
                                 (85, 84, 8, "stale SERVICE"))
                split = replay(age * 1000)
                self.assertEqual((split.sent, split.received, split.cycles, split.confirmed),
                                 (240, 240, 24, 23))
                self.assertEqual((split.stop, split.stale_since, split.degraded), ("", 12147, degraded))
                self.assertGreaterEqual(split.recovered, age * 1000)

    def test_publication_recovers_only_with_a_new_sample(self):
        stalled = service_at(12147, 60000)
        self.assertEqual(stalled, Service(0, 5000, 5867))
        self.assertLess(service_at(5866, 60000).sample, stalled.sample)
        self.assertEqual(service_at(59999, 60000), stalled)
        recovered = service_at(60000, 60000)
        self.assertGreater(recovered.sample, stalled.sample)
        self.assertFalse(recovered.stale(60000))

    def test_cycle_health_does_not_extend_pressure_freshness(self):
        for recovery in (11000, 120000):
            early = replay(recovery)
            late = replay(recovery, pressure_last=True)
            self.assertEqual((early.confirmed, late.confirmed), (23, 23))
            self.assertEqual((early.max_pressure_age_at_release,
                              early.max_pressure_age_before_replacement,
                              early.pressure_hidden_ms), (9000, 19000, 22 * 4000))
            self.assertEqual((late.max_pressure_age_at_release,
                              late.max_pressure_age_before_replacement,
                              late.pressure_hidden_ms), (1000, 11000, 0))

    def test_explicit_error_after_two_degraded_cycles_still_stops(self):
        for fault in ("lost_session", "second_reader", "service_error",
                      "changed_publisher", "unreadable", "wrong_station"):
            with self.subTest(fault=fault):
                result = replay(60000, fault=fault, fault_at=30000)
                self.assertEqual((result.stop, result.degraded, result.recovered),
                                 (fault, 2, None))
                self.assertEqual((result.cycles, result.sent, result.received), (10, 103, 102))

    def test_no_fallback_to_stale_values_or_reconnect_on_fault(self):
        for fault in ("lost_session", "second_reader", "service_error",
                      "changed_publisher", "unreadable", "wrong_station"):
            with self.subTest(fault=fault):
                result = replay(60000, fault=fault)
                self.assertEqual((result.stop, result.sent, result.received), (fault, 85, 84))
        for fault in ("crc", "single", "closed", "wrong_size"):
            with self.subTest(fault=fault):
                result = replay(60000, fault=fault)
                self.assertEqual((result.stop, result.sent, result.received),
                                 ("invalid response", 85, 84))
        self.assertEqual(replay(60000, delay=5001).stop, "timeout")
        self.assertEqual(replay(60000, fault="slow").stop, "expired MAIN")
        for fault in ("map", "invalid_pressure", "frozen", "reverse"):
            with self.subTest(fault=fault):
                result = replay(60000, fault=fault)
                self.assertIn(result.stop, ("invalid PLC data", "counter"))
                self.assertEqual((result.cycles, result.confirmed), (8, 7))

    def test_same_length_crc_is_not_proof_of_freshness(self):
        # The reply does not echo the start address. No attempt to reuse
        # an ambiguous stream after a timeout is supported by this model.
        bus = MemoryRTU({2302: 270}, late=frame(bytes([1, 3, 2, 0, 99])))
        self.assertEqual(fc03(bus, "rtu-over-tcp", 1, 2302, 1), [99])

    def test_only_memory_fc03(self):
        with patch("socket.socket", side_effect=AssertionError("network access")):
            self.assertEqual(replay().received, 240)
        with self.assertRaises(ProtocolError):
            MemoryRTU({}).sendall(frame(bytes([1, 6, 0, 0, 0, 0])))


if __name__ == "__main__":
    unittest.main()

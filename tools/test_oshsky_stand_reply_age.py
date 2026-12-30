"""A stand V4 pressure counterexample in memory. No network or live data."""
import unittest

from check_oshsky_pressure_pair import MemoryRTU
from oshsky_gateway_lab.association import SIZES
from oshsky_gateway_lab.same_size import select_rtu
from oshsky_modbus_readonly import fc03
from oshsky_reserve import PLAN, DEADLINE_MS, RETRY_MS, Reserve
from oshsky_reserve_lab import Lab


class Wire(MemoryRTU):
    def sendall(self, request):
        super().sendall(request)
        self.query, self.reply = request, self.pending


def replay(delayed, *, quality=1):
    """Two worlds share the exact observations up to the publication decision.

    The first pressure reply is withheld. Either it is lost and the new
    pressure is 104, or it arrives during the second complete cycle when
    pressure is actually 117. No assumption that a real modem queues this way.
    """
    source = Lab()
    pressure = PLAN.index((2300, 9))
    previous = 16400
    start = previous + DEADLINE_MS + RETRY_MS[0]
    cycle_ms = 400 * len(PLAN)
    latency = 310
    source.time = previous
    source.overrides.update({2302: 104, 2303: quality})
    saved = Wire(source.words())

    def timeout(_):
        raise TimeoutError

    saved.recv = timeout
    try:
        fc03(saved, "rtu-over-tcp", 1, *PLAN[pressure])
    except TimeoutError:
        trace = [(previous, saved.query, previous + DEADLINE_MS, None)]
    else:
        raise AssertionError("first request should time out")
    counters, pressures = [], []
    for cycle in range(2):
        for i, (address, count) in enumerate(PLAN):
            sent = start + cycle * cycle_ms + i * 400
            source.time = sent
            source.overrides[2302] = 101 if cycle == 0 else (117 if delayed else 104)
            old = delayed and cycle == 1 and i == pressure
            words = source.words()
            # r1q copies the running counter into two other groups. Neither
            # copy belongs to the nine words of the pressure response.
            words[2508] = words[3648] = words[2840]
            bus = Wire(words, late=saved.reply if old else None)
            values = fc03(bus, "rtu-over-tcp", 1, address, count)
            trace.append((sent, bus.query, sent + latency, bus.reply))
            if address == 2840:
                counters.append(values[0])
            if i == pressure:
                ok = Reserve._pressure_ok(dict(enumerate(values, address)))
                pressures.append(values[2] if ok else None)
    target = start + cycle_ms + pressure * 400
    age = target + latency - (previous if delayed else target)
    return trace, pressures, counters, age, source.words()[2302]


class StandAge(unittest.TestCase):
    def test_frame_validation_is_not_pressure_quality(self):
        good = replay(True)
        bad = replay(True, quality=0)
        self.assertEqual(good[1], [101, 104])
        self.assertEqual(bad[1], [None, None])
        self.assertEqual(good[2:], bad[2:])
        self.assertEqual(len(good[0]), len(bad[0]))

    def test_counter_can_detect_seen_but_not_every_unseen_reply(self):
        # A new-to-us counter is not a nonce. A missed sample can fit between
        # the last accepted count and the current one even at wraparound.
        address, count = PLAN[8]
        self.assertTrue(address <= 2508 < address + count)
        for last in (100, 65534, 65535):
            seen = Wire({2508: last, 2501: 200, 2511: 2})
            lost = Wire({2508: (last+1) % 65536, 2501: 230, 2511: 2})
            for stream in (seen, lost):
                fc03(stream, "rtu-over-tcp", 1, address, count)
            for saved, change in ((seen.reply, 0), (lost.reply, 1)):
                actual = {2508: (last+2) % 65536, 2501: 260, 2511: 2}
                replayed = Wire(actual, late=saved)
                values = fc03(replayed, "rtu-over-tcp", 1, address, count)
                self.assertEqual((values[2508-address] - last) % 65536, change)
                self.assertNotEqual(values[2501-address], actual[2501])

    def test_same_wire_different_pressure_and_age(self):
        fresh = replay(False)
        stale = replay(True)
        self.assertEqual(tuple(5 + n * 2 for _, n in PLAN), SIZES)
        self.assertEqual(fresh[:3], stale[:3])
        self.assertEqual(fresh[3:], (310, 104))
        self.assertEqual(stale[3:], (24510, 117))
        trace, pressures, counters = fresh[:3]
        self.assertEqual(len(trace), 37)
        self.assertEqual(pressures, [101, 104])
        self.assertEqual((counters[1] - counters[0]) % 65536, 7)
        pressure = [entry for entry in trace if entry[1] == trace[0][1]]
        self.assertEqual(len(pressure), 3)
        sent, _, received, wire = pressure[-1]
        self.assertEqual((sent, received, len(wire)), (40600, 40910, 23))
        # Separate single-attempt comparison, with no further sends during
        # the hold. The replay above does not insert a 500 ms receive pause.
        choices = select_rtu(23, sent, [(received, wire)], pressure[1][-1])
        self.assertEqual(choices, dict(strict=None, first=0, hold500=0, changed=0))

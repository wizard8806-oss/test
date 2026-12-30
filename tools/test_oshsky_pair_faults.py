"""Fault injection into pending synthetic replies, without opening any sockets."""
import random
import unittest

from oshsky_pair_reserve_lab import OSH, STAND, Pair
from oshsky_reserve import DEADLINE_MS, PLAN, RETRY_MS


SPACING = 400
LATENCY = 310
CYCLE = len(PLAN) * SPACING
FIRST = 2 * CYCLE - SPACING + LATENCY
PRESSURE = PLAN.index((2300, 9)) * SPACING
COUNTER = PLAN.index((2840, 17)) * SPACING


class PairFaultTests(unittest.TestCase):
    def primed(self):
        pair = Pair(tagged=True)
        pair.advance(FIRST)
        for key in (OSH, STAND):
            self.assertIsNotNone(pair.readings()[key].pressure_cbar)
        return pair

    def test_swapped_identical_pressure_responses_are_ambiguous(self):
        pair = self.primed()
        for link in pair.links.values():
            link.overrides.update(dict.fromkeys(range(2300, 2309), 0))
            link.overrides.update({2302: 291, 2303: 1, 2308: 1})
        pair.advance(2 * CYCLE + PRESSURE - pair.now)
        a, b = (pair.readers[key].pending for key in (OSH, STAND))
        self.assertEqual(a.data, b.data)  # Including the CRC and byte count.
        self.assertIs(a.origin, a.attempt)
        self.assertIs(b.origin, b.attempt)
        self.assertIsNot(a.attempt, b.attempt)
        a.data, b.data = b.data, a.data
        a.origin, b.origin = b.origin, a.origin
        pair.advance(LATENCY)
        self.assertEqual(pair.readings(), {OSH: None, STAND: None})
        for reader in pair.readers.values():
            self.assertEqual(reader.state, "waiting")
            self.assertEqual(reader.stats["published"], 1)

    def test_malformed_or_unproven_reply_only_invalidates_its_route(self):
        for route, peer in ((OSH, STAND), (STAND, OSH)):
            for error in ("duplicate", "unknown", "crc", "zero", "foreign"):
                with self.subTest(route=route, error=error):
                    pair = self.primed()
                    old = pair.readings()[peer]
                    pair.advance(2 * CYCLE - pair.now)
                    req = pair.readers[route].pending
                    if error == "duplicate":
                        req.data += req.data
                    elif error == "unknown":
                        req.origin = None
                    elif error == "crc":
                        req.data = req.data[:-1] + bytes([req.data[-1] ^ 1])
                    elif error == "zero":
                        req.data = b"\x00"
                    else:
                        other = pair.readers[peer].pending
                        req.data, req.origin = other.data, other.origin
                    pair.advance(LATENCY)
                    self.assertIsNone(pair.readings()[route])
                    self.assertEqual(pair.readings()[peer], old)
                    sent = pair.links[route].requests
                    pair.advance(CYCLE)
                    self.assertEqual(pair.links[route].requests, sent)
                    self.assertNotEqual(pair.readings()[peer].counter, old.counter)

    def test_timed_out_pressure_replayed_on_second_cycle_after_reconnect(self):
        pair = self.primed()
        link = pair.links[OSH]
        first_send = 2 * CYCLE + PRESSURE
        pair.advance(first_send - pair.now - 1)
        link.latency = DEADLINE_MS + 1000
        pair.advance(1)
        old = pair.readers[OSH].pending
        link.latency = LATENCY
        link.overrides[2302] = 333
        pair.advance(DEADLINE_MS)
        self.assertIsNone(pair.readings()[OSH])
        retry = pair.now + RETRY_MS[0]
        pair.advance(retry + CYCLE + PRESSURE - pair.now)
        new = pair.readers[OSH].pending
        self.assertIsNone(pair.readings()[OSH])
        self.assertEqual(len(old.data), len(new.data))
        self.assertNotEqual(old.data, new.data)
        self.assertIsNot(old.origin, new.attempt)
        new.data, new.origin = old.data, old.origin
        pair.advance(LATENCY)
        self.assertEqual(pair.readers[OSH].state, "waiting")
        pair.advance(CYCLE)
        self.assertIsNone(pair.readings()[OSH])
        self.assertEqual(pair.readers[OSH].stats["published"], 1)
        self.assertGreater(pair.readers[STAND].stats["published"], 4)
        pair.advance(RETRY_MS[1] + FIRST - CYCLE)
        self.assertEqual(pair.readings()[OSH].pressure_cbar, 333)

    def test_stalled_counter_does_not_borrow_progress_from_peer(self):
        pair = self.primed()
        old = pair.readings()
        pair.links[STAND].overrides[2840] = old[STAND].counter
        pair.advance(2 * CYCLE + COUNTER + LATENCY - pair.now)
        self.assertIsNone(pair.readings()[STAND])
        self.assertEqual(pair.readers[STAND].reason, "counter")
        pair.advance(CYCLE)
        self.assertNotEqual(pair.readings()[OSH].counter, old[OSH].counter)

    def test_hour_of_mixed_faults_keeps_healthy_reader_on_schedule(self):
        faults = ("drop", "bad_crc", "timeout", "late", "duplicate", "zero")
        for affected, healthy in ((OSH, STAND), (STAND, OSH)):
            rng = random.Random(708)
            p = Pair(tagged=True)
            link = p.links[affected]
            peer = p.readers[healthy]
            injected = hidden = 0
            for second in range(3600):
                if second % 87 == 43:
                    link.fault = rng.choice(faults)
                link.latency = rng.randrange(240, 426)
                sent = link.requests
                p.advance(1000)
                if link.requests > sent and link.fault:
                    link.fault = None
                    injected += 1
                values = p.readings()
                self.assertFalse(p.reason)
                expected = max(0, (p.now - FIRST) // CYCLE + 1)
                self.assertEqual(peer.stats["published"], expected)
                self.assertEqual(bool(values[healthy]), bool(expected))
                self.assertEqual(peer.last_publication, FIRST + (expected-1)*CYCLE if expected else None)
                self.assertEqual(p.links[healthy].requests, p.now // SPACING + 1)
                for route, value in values.items():
                    if value is None:
                        continue
                    self.assertTrue(0 <= p.now - value.counter_ms < 15000)
                    if p.now - value.pressure_ms >= 15000:
                        self.assertEqual(route, affected)
                        self.assertIsNone(value.pressure_cbar)
                        self.assertIsNone(value.channel)
                        hidden += 1
                    else:
                        self.assertEqual(value.pressure_cbar, 272 if route == OSH else 104)
                    self.assertEqual(value.hz2_tenths, 251 if p.now - value.hz2_ms < 15000 else None)
            self.assertEqual((injected, peer.stats["published"]), (41, 499))
            self.assertGreater(hidden, 0)
            self.assertEqual(p.readers[affected].stats["confirmed_sessions"], injected + 1)
            p.stop()
            self.assertTrue(all(bus.opens == bus.closes for bus in p.links.values()))

    def test_bad_pressure_hides_old_value_until_next_full_valid_cycle(self):
        pair = self.primed()
        link = pair.links[OSH]
        link.overrides[2303] = 0
        pair.advance(2 * CYCLE + PRESSURE + LATENCY - pair.now)
        self.assertIsNone(pair.readings()[OSH].pressure_cbar)
        self.assertIsNone(pair.readings()[OSH].channel)
        self.assertIsNotNone(pair.readings()[STAND].pressure_cbar)
        link.overrides.update({2302: 318, 2303: 1, 2308: 2})
        pair.advance(CYCLE)  # Good pressure arrived, cycle still incomplete.
        self.assertIsNone(pair.readings()[OSH].pressure_cbar)
        pair.advance(FIRST + 2 * CYCLE - pair.now)
        value = pair.readings()[OSH]
        self.assertEqual((value.pressure_cbar, value.channel), (318, 2))

    def test_failed_release_on_retry_latches_stop_for_both(self):
        pair = self.primed()
        pair.advance(2 * CYCLE - pair.now)
        pair.readers[STAND].pending.origin = None
        pair.advance(LATENCY)
        self.assertIsNotNone(pair.readings()[OSH])
        pair.advance(RETRY_MS[0])
        pair.links[STAND].release_ok = False
        pair.readers[STAND].pending.origin = None
        pair.advance(LATENCY)
        self.assertEqual(pair.readings(), {OSH: None, STAND: None})
        sent = {k: link.requests for k, link in pair.links.items()}
        pair.links[STAND].release_ok = True
        pair.advance(2 * RETRY_MS[-1])
        self.assertEqual({k: link.requests for k, link in pair.links.items()}, sent)
        self.assertEqual(pair.readings(), {OSH: None, STAND: None})


if __name__ == "__main__":
    unittest.main()

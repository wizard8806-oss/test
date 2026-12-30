"""Virtual time and connection ownership tests for the offline pair."""
import socket
import unittest
from unittest.mock import patch

from oshsky_pair_reserve_lab import OSH, STAND, ROUTES, BINDINGS, Pair
from oshsky_reserve import PLAN, Unsafe
from check_oshsky_pressure_pair import frame


class PairTests(unittest.TestCase):
    def setUp(self):
        self.pair = Pair(tagged=True)
        self.osh, self.stand = (self.pair.links[r] for r in ROUTES)

    def test_closed_by_default_even_with_identical_register_maps(self):
        for tagged in (False, None, "yes", 1):
            pair = Pair(tagged=tagged)
            pair.advance(60000)
            self.assertTrue(pair.reason)
            self.assertEqual(pair.readings(), dict.fromkeys(ROUTES))
            for link in pair.links.values():
                self.assertEqual((link.requests, link.opens), (0, 0))

    def test_two_cycles_one_owner_fc03_only_no_network(self):
        p = self.pair
        with patch.object(socket, "socket", side_effect=AssertionError("socket")):
            p.advance(14309)
            self.assertEqual(p.readings(), dict.fromkeys(ROUTES))
            p.advance(1)
            self.assertEqual([p.readings()[r].pressure_cbar for r in ROUTES], [272, 104])
            for route, link in p.links.items():
                self.assertEqual(link.proof, (p.owner, route, 1))
                self.assertEqual(link.requests, 2 * len(PLAN))
                exchange = link.stream(1, *PLAN[0], object())
                for function in (4, 6, 16):
                    with self.assertRaises(Unsafe):
                        exchange.sendall(frame(bytes([1, function, 0, 0, 0, 1])))
                bad_block = link.stream(1, 1, 1, object())
                with self.assertRaises(Unsafe):
                    bad_block.issue()
                self.assertEqual(link.requests, 2 * len(PLAN))
            p.stop()
            self.assertEqual(p.readings(), dict.fromkeys(ROUTES))
            for link in p.links.values():
                self.assertEqual(link.opens, link.closes)

    def test_any_third_client_even_on_spare_branch_blocks_both(self):
        for route in BINDINGS:
            for ms in (0, 14400):
                with self.subTest(route=route, ms=ms):
                    p = Pair(tagged=True)
                    if ms:
                        p.advance(ms)
                    before = [link.requests for link in p.links.values()]
                    p.foreign_clients = (route,)
                    p.advance(1)
                    p.foreign_clients = ()
                    p.advance(120000)
                    self.assertEqual(p.reason, "gateway_changed")
                    self.assertEqual([link.requests for link in p.links.values()], before)
                    self.assertEqual(p.readings(), dict.fromkeys(ROUTES))

    def test_unconfirmed_owner_or_new_route_latches_stop_during_receive(self):
        for fault in ("map", "generation", "changed_owner", "grant", "unknown", "stale",
                      "bool_session", "bool_epoch", "unclear"):
            with self.subTest(fault=fault):
                p = Pair(tagged=True)
                p.advance(14400)
                link = p.links[STAND]
                if fault == "map":
                    p.bindings = (STAND, OSH, *BINDINGS[2:])
                elif fault == "generation":
                    link.epoch += 1
                elif fault == "changed_owner":
                    link.proof = (object(), STAND, link.session)
                elif fault == "grant":
                    link.proof = p.links[OSH].proof
                elif fault == "unknown":
                    link.tagged = False
                elif fault == "bool_session":
                    link.proof = (p.owner, STAND, True)
                elif fault == "bool_epoch":
                    link.epoch = True
                elif fault == "unclear":
                    link.clear = "unknown"
                else:
                    link.bound = False
                self.assertEqual(p.readings(), dict.fromkeys(ROUTES))
                p.advance(90000)
                self.assertTrue(p.reason)
                self.assertEqual([l.requests for l in p.links.values()], [37, 37])

    def test_lost_route_or_competing_client_at_arrival(self):
        for failure in ("change", "compete", "misspelled"):
            with self.subTest(failure=failure):
                p = Pair(tagged=True)
                p.links[STAND].fault = failure
                p.advance(20000)
                self.assertTrue(p.reason)
                self.assertEqual(p.readings(), dict.fromkeys(ROUTES))

    def test_substitute_payload_but_leave_original_marker(self):
        p = self.pair
        p.advance(9200)
        a, b = (p.readers[route].pending for route in ROUTES)
        self.assertNotEqual(a.data, b.data)
        a.data = b.data
        p.advance(5400)
        self.assertIsNone(p.readings()[OSH])
        self.assertEqual(p.readers[OSH].reason, "ambiguous")
        self.assertEqual(p.readings()[STAND].pressure_cbar, 104)

    def test_one_hour_without_main_and_two_separate_confirmations(self):
        p = self.pair
        p.advance(14400)
        p.set_main(False)
        p.confirm(STAND)
        p.advance(3600000)
        for link in p.links.values():
            self.assertEqual((link.requests, link.opens, link.closes), (37, 1, 1))
        p.set_main(True)
        p.confirm(OSH)
        p.advance(24309)
        self.assertEqual(p.readings(), dict.fromkeys(ROUTES))
        p.advance(1)
        self.assertIsNotNone(p.readings()[OSH])
        self.assertIsNone(p.readings()[STAND])
        self.assertEqual(self.stand.requests, 37)
        p.confirm(STAND)
        p.advance(60000)
        self.assertTrue(all(p.readings().values()))
        self.assertEqual(self.stand.requests, 37 + 36)

    def test_new_route_generation_while_waiting_never_reopens(self):
        p = self.pair
        self.osh.fault = "timeout"
        p.advance(5000)
        self.osh.epoch += 1
        self.osh.fault = None
        p.advance(20000)
        self.assertEqual(p.reason, "unverified_identity")
        self.assertEqual(self.osh.opens, 1)
        self.assertEqual(p.readings(), dict.fromkeys(ROUTES))

    def test_cannot_restore_lost_proof_between_send_and_receipt(self):
        p = self.pair
        p.advance(14400)
        self.stand.clear = False
        p.advance(1)
        p.confirm(STAND)
        p.advance(7200)
        self.assertEqual(p.reason, "unverified_identity")
        self.assertEqual(p.readings(), dict.fromkeys(ROUTES))

    def test_second_main_loss_while_priming_discards_partial_cycle(self):
        p = self.pair
        p.advance(14400)
        for delay in (10000, 20000):
            p.set_main(False)
            p.set_main(True)
            for route in ROUTES:
                p.confirm(route)
            p.advance(delay + 14309)
            self.assertEqual(p.readings(), dict.fromkeys(ROUTES))
        p.advance(1)
        self.assertTrue(all(p.readings().values()))

    def test_each_service_clock_is_independent(self):
        p = self.pair
        self.osh.service_age = 13000
        p.advance(14400)
        self.assertEqual(self.osh.requests, 0)
        self.assertIsNotNone(p.readings()[STAND])
        self.osh.service_age = 0
        p.advance(30000)
        self.assertIsNotNone(p.readings()[OSH])
        self.osh.service_age = 120000
        p.advance(72000)
        self.assertTrue(all(p.readings().values()))
        self.assertEqual(p.readers[OSH].stats["late_service_cycles"], 10)
        self.assertEqual(p.readers[STAND].stats["late_service_cycles"], 0)

    def test_slow_response_does_not_renew_older_pressure_or_delay_peer(self):
        p = self.pair
        p.advance(14310)
        self.osh.latency = 1050
        stamp = p.readings()[OSH].pressure_ms
        p.advance(stamp + 14999 - p.now)
        self.assertEqual(p.readings()[OSH].pressure_cbar, 272)
        p.advance(1)
        self.assertIsNone(p.readings()[OSH].pressure_cbar)
        self.assertIsNotNone(p.readings()[OSH].hz2_tenths)
        self.assertEqual(p.readings()[STAND].pressure_cbar, 104)
        p.advance(3000)
        self.assertIsNone(p.readings()[OSH])
        self.assertEqual(p.readers[STAND].stats["published"], 2)

    def test_waiting_on_either_route_does_not_shift_the_other_schedule(self):
        for route, peer in ((STAND, OSH), (OSH, STAND)):
            p = Pair(tagged=True)
            p.links[route].latency = 5000
            p.advance(14310 + 7200 * 20)
            self.assertIsNone(p.readings()[route])
            self.assertEqual(p.readers[peer].stats["published"], 21)
            self.assertEqual(p.readers[peer].last_publication, p.now)
            self.assertLessEqual(p.links[route].requests, 6)

    def test_operator_stop_during_flight_and_backoff(self):
        for elapsed in (1, 14400, 19400):
            p = Pair(tagged=True)
            p.links[STAND].fault = "timeout"
            p.advance(elapsed)
            p.stop()
            sent = [l.requests for l in p.links.values()]
            p.set_main(False)
            p.set_main(True)
            p.advance(24 * 3600_000)
            self.assertEqual(p.reason, "operator_stop")
            self.assertEqual([l.requests for l in p.links.values()], sent)
            self.assertEqual(p.readings(), dict.fromkeys(ROUTES))
            self.assertTrue(all(l.opens == l.closes for l in p.links.values()))

    def test_pacing_and_display_gaps_without_an_extra_read(self):
        # Vary order only in this isolated comparison. The approved table of
        # FC03 requests and the production programs are never patched.
        tail = ((2498, 16), (2300, 9), (2840, 17))
        reordered = tuple(block for block in PLAN if block not in tail) + tail
        self.assertCountEqual(reordered, PLAN)
        for plan, ms, ages in (
                (PLAN, 575, (17825, 16100, 13800)),
                (reordered, 575, (11500, 12075, 10925)),
                (reordered, 714, (14280, 14994, 13566)),
                (reordered, 715, (14300, 15015, 13585))):
            with self.subTest(latency=ms, order=plan[-1]), patch("oshsky_reserve.PLAN", plan):
                pair = Pair(tagged=True)
                pair.links[STAND].latency = ms
                cycle = len(PLAN) * ms
                pair.advance(2 * cycle)
                value = pair.readings()[STAND]
                stamps = value.pressure_ms, value.hz2_ms, value.counter_ms
                self.assertEqual(tuple(3 * cycle - t for t in stamps), ages)
                for expires, field in sorted(((stamps[0] + 15000, "pressure_cbar"),
                                              (stamps[1] + 15000, "hz2_tenths"))):
                    if expires < 3 * cycle:
                        pair.advance(expires - 1 - pair.now)
                        self.assertIsNotNone(getattr(pair.readings()[STAND], field))
                        pair.advance(1)
                        self.assertIsNone(getattr(pair.readings()[STAND], field))
                pair.advance(3 * cycle - 1 - pair.now)
                self.assertEqual(pair.links[STAND].requests, 3 * len(PLAN))
                before = pair.readings()[STAND]
                self.assertEqual(before.pressure_cbar is None, ages[0] > 15000)
                self.assertEqual(before.hz2_tenths is None, ages[1] > 15000)
                pair.advance(1)
                self.assertIsNotNone(pair.readings()[STAND].pressure_cbar)
                self.assertIsNotNone(pair.readings()[STAND].hz2_tenths)
                self.assertEqual(pair.readers[STAND].stats["published"], 2)
                pair.stop()

    def test_priority_groups_with_at_most_two_reads_per_rolling_second(self):
        # Synthetic pace on both branches, with one delayed reply per trial.
        # Only the last six groups are assessed for the 15 s display budget.
        tail = (3610, 2800, 2550, 2498, 2300, 2840)
        plan = tuple(b for b in PLAN if b[0] not in tail) + tuple((a, dict(PLAN)[a]) for a in tail)
        self.assertCountEqual(plan, PLAN)
        for extra in (0, 500, 1000):
            for position in range(18):
                with self.subTest(delay=extra, slot=position), patch("oshsky_reserve.PLAN", plan):
                    p = Pair(tagged=True)
                    starts = []
                    previous = 0
                    for i in range(54):
                        latency = 600 if i % 18 < 10 else 500
                        if i == 36 + position:
                            latency += extra
                        for link in p.links.values():
                            link.latency = latency
                        p.advance(previous)
                        for link in p.links.values():
                            self.assertEqual(link.requests, i + 1)
                        if len(starts) >= 2:
                            self.assertGreaterEqual(p.now - starts[-2], 1000)
                        starts.append(p.now)
                        previous = latency
                    p.advance(previous - 1)
                    before = p.readings()[STAND]
                    self.assertEqual((before.pressure_cbar, before.hz2_tenths), (104, 251))
                    p.advance(1)
                    self.assertEqual(p.readers[STAND].stats["published"], 2)
                    self.assertEqual(p.readers[STAND].last_publication, 30000 + extra)
                    self.assertNotEqual(p.readings()[STAND].counter, before.counter)
                    ages = [p.now - t for t in starts[30:36]]
                    self.assertEqual(ages, [13000 - 500 * i + extra for i in range(6)])
                    self.assertEqual(ages[-3:], [p.now - t for t in
                                                 (before.hz2_ms, before.pressure_ms, before.counter_ms)])
                    p.stop()

    def test_office_order_budget_for_single_publication(self):
        # Independently reconstruct the stand timings reported in office
        # trial 710, assuming 500 ms slots and 250 ms to the release point.
        original = tuple(range(1, 19))
        third = (1, 2, 3, 4, 5, 7, 8, 11, 14, 15, 12, 10, 17, 18, 16, 9, 6, 13)
        self.assertCountEqual(third, original)

        def ages(order):
            return {group: 10000 + 250 + (17-i) * 500 for i, group in enumerate(order)}

        before, after = ages(original), ages(third)
        self.assertEqual((before[6], after[6], after[9], after[13]), (16250, 10750, 11250, 10250))
        self.assertEqual((before[11], after[11]), (13750, 15250))
        previously_continuous = {group for group, age in before.items() if age <= 15000}
        self.assertEqual(len(previously_continuous | {6}), 11)
        self.assertEqual({g for g in previously_continuous if after[g] > 15000}, {11})
        # Eleven starts require at least 5 s at two per rolling second.
        self.assertGreater(5 * 1000, 15000 - 10000 - 250)

    def test_monotonic_clock(self):
        for value in (-1, True, 0.5):
            with self.assertRaises(ValueError):
                self.pair.advance(value)


if __name__ == "__main__":
    unittest.main()

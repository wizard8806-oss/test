"""Verify the timing fixture and the limits of its independent upstreams."""
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase
from unittest.mock import patch

from oshsky_gateway_lab import association, pump2_cycle as lab
from oshsky_gateway_lab.drain_trials import response


class PumpCycle(TestCase):
    def test_intervals(self):
        self.assertEqual(lab.SIZES, association.SIZES)
        self.assertEqual((len(lab.REPLY_MS), len(lab.GAPS_MS)), (18, 18))
        self.assertEqual((sum(lab.REPLY_MS), sum(lab.GAPS_MS)), (5723, 1332))

    def test_period_includes_last_gap_but_excludes_boundary_response(self):
        clock = [0]

        def advance(seconds):
            clock[0] += round(seconds * 1e9)

        def service(_, step, mode):
            advance(lab.REPLY_MS[step % 18] / 1000)
            return True

        with patch.object(lab.time, "monotonic_ns", lambda: clock[0]), \
                patch.object(lab.time, "sleep", advance), patch.object(lab, "run_read", service):
            self.assertEqual(lab.cycle(None, "direct"), (18, 7055, 6019))
        self.assertEqual(clock[0], (7055 + 253) * 1_000_000)

    def test_fourth_read_needs_independent_source(self):
        with ThreadPoolExecutor(max_workers=1) as worker, \
                patch.object(lab, "REPLY_MS", (1,) * 18):
            for mode in ("direct", "bridge", "adaptive"):
                self.assertEqual(lab.run_read(worker, 3, mode), response(57, 1003))
            self.assertIsNone(lab.run_read(worker, 3, "history"))
            self.assertIsNone(lab.run_read(worker, 3, "risk"))
            for step, mode in ((-1, "direct"), (91, "bridge"), (0, "send")):
                with self.assertRaises(RuntimeError):
                    lab.run_read(worker, step, mode)

    def test_prefixed_group_and_delayed_group_two(self):
        with ThreadPoolExecutor(max_workers=1) as worker:
            self.assertEqual(lab.run_read(worker, 14, "zero"), response(17, 1014))
            self.assertIsNone(lab.run_read(worker, 3, "late"))

    def test_extended_window_only_in_new_modes(self):
        for mode in ("extended", "gap945", "gap1214"):
            self.assertIs(lab.route_for(mode), lab.exchange_after_zero)
        for mode in ("zero", "adaptive", "risk", "late"):
            self.assertIs(lab.route_for(mode), lab.exchange_adaptive)
        self.assertIs(lab.route_for("bridge"), lab.exchange)
        for mode in ("gap945", "gap1214"):
            step, first, gap = lab.PREFIX[mode]
            self.assertEqual((step, lab.SIZES[step]), (4, 9))
            self.assertIn((first, gap), ((252, 945), (5, 1214)))
            with ThreadPoolExecutor(max_workers=1) as worker:
                self.assertEqual(lab.run_read(worker, step, mode), response(9, 1004))

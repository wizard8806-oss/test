"""Synthetic FC03 tests and independent checks of the isolated TCP recordings."""
import csv
from itertools import product
from pathlib import Path
import unittest

from oshsky_gateway_lab.drain import FirstReply, Recovery
from oshsky_gateway_lab.drain_trials import (
    Queue, cancelled, controls, framed, grid, recover, request, response,
)
from oshsky_gateway_lab.zero_stream import Rejected


class Drain(unittest.TestCase):
    def test_control_and_delay_matrices(self):
        self.assertEqual(controls(), (14, 6))
        self.assertEqual(grid(history=()), (20, 1, 5, 19, 16))
        self.assertEqual(grid(history=(13, 37)), (0, 0, 0, 45, 36))
        self.assertEqual(grid(old_size=37, history=(37,)), (20, 0, 0, 25, 16))

    def test_invalidate_before_half_close(self):
        window = FirstReply(request(13), 0, possible_old=(37,))
        window.advance(1, response(13, 1700))
        self.assertEqual(window.state, "holding")
        peer = Queue([(7, response(13, 1700)), (9, b"")])
        peer.ms = 2

        def finish():
            self.assertEqual(window.state, "cancelled")
            self.assertTrue(window.parser.closed)
            with self.assertRaises(Rejected):
                window.advance(550)
            peer.ended = True

        peer.finish_sending = finish
        recovery = Recovery(window, peer, peer.now)
        self.assertEqual(recovery.closed.discarded, 13)
        self.assertIsNone(window.result)
        self.assertTrue(peer.closed)

    def test_faults_always_close_and_block(self):
        def failing():
            raise OSError()

        for cause in ("close", "io", "clock", "invalid", "timeout"):
            with self.subTest(cause=cause):
                peer = Queue([(1, b"")])
                if cause == "io":
                    peer.finish_sending = failing
                elif cause == "close":
                    def fail_close():
                        peer.closed = True
                        failing()
                    peer.close = fail_close
                elif cause == "invalid":
                    peer.read_until = lambda *_: None
                elif cause == "clock":
                    peer.ms = 2
                else:
                    def late_close():
                        peer.closed = True
                        peer.ms = 500
                    peer.close = late_close
                recovery = Recovery(cancelled(), peer, peer.now)
                self.assertEqual(recovery.closed.reason, cause)
                self.assertTrue(peer.closed)
                with self.assertRaises(Rejected):
                    recovery.connected(9000)

    def test_one_read_after_confirmed_close(self):
        recovery = recover([(498, bytes(512)), (499, b"")])
        with self.assertRaises(Rejected):
            recovery.first(request(13), 3800)
        with self.assertRaises(Rejected):
            recovery.connected(3498)
        recovery.connected(3499)
        with self.assertRaises(Rejected):
            recovery.connected(3500)
        with self.assertRaises(Rejected):
            recovery.first(request(13), 3698)
        window = recovery.first(request(13), 3699)
        with self.assertRaises(Rejected):
            recovery.first(request(13), 3700)
        window.advance(3700, response(13, 3000))
        window.advance(4201)
        self.assertEqual(window.state, "ambiguous")
        self.assertIsNone(window.result)

    def test_valid_reply_after_zero_and_hold_edge(self):
        fresh = response(13, 3000)
        for duplicate in (None, b"x", b"", response(13, 1000)):
            window = FirstReply(request(13), 0, possible_old=(37,))
            window.advance(1, bytes(1))
            window.advance(100, fresh[:5])
            window.advance(175, fresh[5:])
            window.advance(675, duplicate)
            self.assertIsNone(window.result)
            if duplicate is None:
                window.advance(676)
                self.assertEqual(window.result, fresh)
            else:
                self.assertEqual(window.state, "second")

    def test_no_writes_exceptions_or_corruption(self):
        for function in (6, 16):
            with self.assertRaises(Rejected):
                FirstReply(framed(bytes([1, function, 0, 1, 0, 1])), 0)
        for at, data, reason in (
            (25, framed(bytes([1, 0x83, 2])), "exception"),
            (25, response(7, 1700), "byte count"),
            (25, response(13, 1700)[:-2] + b"xx", "CRC"),
            (4500, response(13, 1700), "timeout"),
            (5000, None, "timeout"),
        ):
            window = FirstReply(request(13), 0, possible_old=(37,))
            window.advance(at, data)
            self.assertEqual(window.state, reason)
            self.assertIsNone(window.result)


class RecordedDrain(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = (Path(__file__).resolve().parents[1] / "docs" / "reports"
                / "oshsky-drain-gateway-20261229.csv")
        with path.open(encoding="utf-8", newline="") as src:
            cls.rows = list(csv.DictReader(src))

    def test_both_matrices_and_residual_controls(self):
        schedule = list(product(("cycle", "different"), (9,),
                                (2900, 3050, 3150, 3250, 3400, 3650, 3950, 4250, -1),
                                (120, 250, 319, 600, -1)))
        schedule.extend(("cycle", pos, old, new) for pos in (8, 1, 2)
                        for old, new in [(3150, 319), (3250, 600), (3250, 319),
                                         (3250, -1), (-1, 250)])
        keys = ("trial", "scenario", "position", "old_target_ms", "fresh_delay_ms")
        self.assertCountEqual([tuple(r[k] for k in keys) for r in self.rows],
                              [tuple(map(str, (trial, *case)))
                               for trial in (1, 2) for case in schedule])

    def test_clocks_discard_and_guard(self):
        for row in self.rows:
            self.assertEqual(int(row["discarded_bytes"]),
                             {8: 7, 1: 13, 2: 57, 9: 37}[int(row["position"])])
            self.assertTrue(0 <= int(row["drain_ms"]) < 500)
            self.assertGreaterEqual(int(row["reconnect_ms"]), 3000)
            self.assertGreaterEqual(int(row["wait_ms"]), 200)
            different = row["scenario"] == "different"
            self.assertIn(int(row["ignored_bytes"]), (0, 37 if different else 13))
            result = row["timing"]
            first, second = int(row["first_rx_ms"]), int(row["second_rx_ms"])
            if result in ("old", "new"):
                self.assertGreaterEqual(first, 0)
                self.assertGreater(int(row["decision_ms"]), first + 500)
                self.assertTrue(second == -1 or second > first + 500)
                if result == "old":
                    self.assertFalse(different)
                    self.assertGreaterEqual(int(row["old_target_ms"]), 3250)
                else:
                    self.assertGreater(int(row["fresh_delay_ms"]), 0)
                self.assertEqual(row["guarded"], "new" if different else "ambiguous")
            else:
                self.assertIn(result, ("timeout", "second", "excess bytes", "byte count"))
                self.assertEqual(row["guarded"], result)
                if result == "second":
                    self.assertTrue(0 <= first <= second <= first + 500)
                if result == "timeout":
                    self.assertGreaterEqual(int(row["decision_ms"]), 5000)

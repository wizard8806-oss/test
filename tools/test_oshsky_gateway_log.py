"""Synthetic log excerpts only."""
from datetime import datetime, timedelta
import unittest

from oshsky_gateway_log import summary
from test_oshsky_night_log import frames

NOW = datetime(2026, 12, 27, 0, 0, 20)
START = NOW - timedelta(seconds=90)


def counter(value, ago, bench=False):
    blob = frames(2840, [value], NOW - timedelta(seconds=ago))
    return blob.replace(b"codex", "Стенд".encode()) if bench else blob


class GatewayLog(unittest.TestCase):
    def test_missing_branch_while_bench_moves(self):
        data = counter(17777, 60, True) + counter(17803, 5, True)
        for encoding in ("utf-8", "cp1251", "utf-16le"):
            repeated = data.decode().encode(encoding)
            report = summary([(NOW, None), (NOW, repeated), (NOW, repeated), (NOW, b"")], START)
            self.assertEqual(report["unreadable"], 1)
            self.assertIsNone(report["kut"]["last_line"])
            self.assertIsNone(report["kut"]["last_counter"])
            self.assertEqual(report["bench"]["pairs"], 2)
            self.assertEqual(report["bench"]["last_counter"][1], 17803)

    def test_separate_requests_and_moving_counter(self):
        a, b = counter(57, 40).splitlines(keepends=True)
        bench = counter(800, 40, True)
        rows = a + bench + b + frames(2554, [32], NOW - timedelta(seconds=10))
        report = summary([(NOW, rows), (NOW, counter(73, 7))], START)
        self.assertEqual(report["kut"]["first_counter"][1], 57)
        self.assertEqual(report["kut"]["last_counter"][1], 73)
        self.assertEqual(report["kut"]["map"][1], 32)
        self.assertEqual(report["bench"]["first_counter"][1], 800)

    def test_no_false_recovery(self):
        tx, rx = counter(125, 5).splitlines(keepends=True)
        other = counter(99, 5, True).splitlines(keepends=True)[1]
        for data in (b"", tx+other, tx+rx[:-1], counter(100, 120), counter(120, -5),
                     (tx+rx).replace(b"codex", b"notcodex"),
                     tx+rx.replace(b"01 03", b"01 04"),
                     tx+rx.replace(b"00 7d", b"00 7c")):
            r = summary([(NOW, data)], START)
            self.assertEqual(r["kut"]["pairs"], 0)
            self.assertIsNone(r["kut"]["last_counter"])
        self.assertEqual(summary([(NOW, tx), (NOW, rx)], START)["kut"]["pairs"], 0)

    def test_single_point_does_not_fill_empty_samples(self):
        r = summary([(NOW, b""), (NOW, counter(30, 3)), (NOW, b"")], START)
        self.assertEqual(r["kut"]["first_counter"], r["kut"]["last_counter"])
        self.assertEqual(r["kut"]["pairs"], 1)
        self.assertIsNone(r["bench"]["last_line"])


if __name__ == "__main__":
    unittest.main()

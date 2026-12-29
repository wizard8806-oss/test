"""In-memory checks and replay of two isolated, recorded experiments."""
from collections import Counter
import csv
from dataclasses import replace
from itertools import product
from pathlib import Path
import unittest

from oshsky_gateway_lab.association import SIZES as V4
from oshsky_gateway_lab.combined_client import SIZES
from oshsky_gateway_lab.field_shapes import counts, shapes
from oshsky_gateway_lab.recovery_sample import History, SHAPES, ROLES
from oshsky_gateway_lab.sample_trials import GOOD, PRIOR, frame, ready, replay, trial_matrix
from oshsky_gateway_lab.sample_windows import results
from oshsky_gateway_lab.zero_stream import Rejected


def recorded(name):
    path = (Path(__file__).resolve().parents[1] / "docs" / "reports"
            / f"oshsky-{name}-20261229.csv")
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


class RecoverySample(unittest.TestCase):
    def test_field_shapes_and_timing_limits(self):
        rows = [r for _,r in shapes()]
        single = [r for r in rows if r["first_bytes"] == 1]
        short = [r for r in rows if r["first_bytes"] == r["expected_bytes"]-1]
        self.assertEqual((len(rows), len(single), len(short)), (10, 6, 4))
        self.assertEqual(sum(r["zero_confirmed"] for r in rows), 9)
        self.assertEqual(sum(r["between_batches_ms"] for r in single), 581)
        self.assertEqual(sum(r["refusals"] for r in single), 0)
        self.assertEqual(sorted(r["refusals"] for r in short), [0, 1, 3, 136])
        self.assertEqual(list(counts()), [(50, 0, 6, 4, 0, 0), (100, 4, 2, 4, 0, 4),
                                          (125, 6, 0, 4, 0, 6), (200, 6, 0, 4, 0, 6),
                                          (500, 6, 0, 4, 0, 6)])

    def test_shapes_fit_prefixes_and_ignore_no_previous_position(self):
        for role, max_words in zip(ROLES, (17, 9, 16, 17)):
            for n in SHAPES[role]:
                self.assertNotIn(n, V4 + SIZES)
                self.assertLessEqual((n-5)//2, max_words)
        self.assertEqual(list(trial_matrix()), [
            (0, (27, 19, 29, 31), 1, 234), (1, (29, 19, 31, 33), 1, 246),
            (2, (29, 21, 31, 33), 1, 258), (3, (31, 21, 33, 35), 1, 270),
            (4, (), 0, 0)])

    def test_missing_history_and_consumption_before_delivery(self):
        for history in (None, [], [0], [27, True], [8], [257]):
            with self.assertRaises(Rejected):
                History(history)
        history = History(V4)
        trial = history.begin()
        with self.assertRaisesRegex(Rejected, "overlap"):
            history.begin()
        trial.issue(3202, recovery=ready())
        self.assertIn(27, history.seen)
        with self.assertRaisesRegex(Rejected, "overlap"):
            trial.issue(3203)
        with self.assertRaisesRegex(Rejected, "retired"):
            trial.advance(3204)
        self.assertEqual(replay(history), GOOD)
        with self.assertRaisesRegex(Rejected, "exhausted"):
            history.begin()

    def test_invalid_mirror_and_rollover(self):
        for mirror in (65535, 0, 1):
            value = replace(GOOD, mirror=mirror)
            self.assertEqual(replay(History(SIZES), values=value), value)
        for values in (replace(GOOD, mirror=2), replace(GOOD, mirror=65534),
                       replace(GOOD, after=65535), replace(GOOD, after=65534),
                       replace(GOOD, after=42)):
            with self.assertRaises(Rejected):
                replay(History(SIZES), values=values)

    def test_zero_frequency_differs_from_unknown(self):
        stopped = replace(GOOD, frequency_x10=0)
        self.assertEqual(replay(History(SIZES), values=stopped), stopped)
        for values, quality in [(stopped, 2), (stopped, 0), (GOOD, 1), (GOOD, 0)]:
            with self.assertRaisesRegex(Rejected, "drive quality"):
                replay(History(SIZES), values=values, step=2, changes={11: quality})
        for step, changes in [(0, {10: 0}), (1, {3: 0}), (2, {9: 0}), (3, {10: 0})]:
            with self.assertRaises(Rejected):
                replay(History(SIZES), step=step, changes=changes)

    def test_fragmentation_crc_deadlines_and_lost_replies(self):
        for step in range(4):
            for mode in ("zero", "split"):
                self.assertEqual(replay(History(SIZES), scenario=mode, step=step), GOOD)
            for mode in ("lost", "crc"):
                with self.assertRaises(Rejected):
                    replay(History(SIZES), scenario=mode, step=step)
        self.assertEqual(replay(History(SIZES), delay=748), GOOD)
        with self.assertRaisesRegex(Rejected, "sample timeout"):
            replay(History(SIZES), delay=749)

    def test_loss_of_history_is_a_real_counterexample(self):
        history = History(SIZES)
        with self.assertRaisesRegex(Rejected, "disconnect"):
            replay(history, scenario="break", step=1)
        old = frame(1, 19, PRIOR)
        with self.assertRaisesRegex(Rejected, "byte count"):
            replay(history, scenario="old", step=1, old=old)
        false = replay(History(SIZES), scenario="old", step=1, old=old)
        self.assertEqual(false, replace(GOOD, pressure_x100=PRIOR.pressure_x100))
        self.assertNotEqual(false, GOOD)

    def test_recorded_times(self):
        rows = recorded("sample-windows")
        self.assertEqual([list(r.values()) for r in rows],
                         [list(map(str, row)) for row in results()])
        self.assertEqual(len(rows), 44)
        for row in rows:
            self.assertEqual(int(row["fresh"]) + int(row["blocked"]), int(row["variants"]))
            if row["case"] not in ("2", "8"):
                self.assertEqual(row["blocked"], "0")

    def test_gateway_sample(self):
        rows = recorded("sample-gateway")
        self.assertCountEqual([(int(r["break_after"]), r["case"], int(r["step"])) for r in rows],
                              [(i,"good",1) for i in range(5)]
                              + [(2,"duplicate",2), (2,"forget",2), (0,"quality",3), (0,"mirror",3)]
                              + list(product((0,), ("ordinary","zero","extra"), range(1,5))))
        for row in rows:
            result = {"duplicate": "byte count", "forget": "stale pressure",
                      "extra": "second", "mirror": "mirror", "quality": "drive quality",
                      "ordinary": "byte count"}.get(row["case"], "fresh")
            if row["break_after"] == "4":
                self.assertEqual((row["result"], row["final_plan"]), ("exhausted", "-"))
                continue
            self.assertEqual(row["result"], result)
            if row["case"] != "forget":
                self.assertFalse(set(row["first_attempt"].split("/")) &
                                 set(row["final_plan"].split("/")))
            self.assertTrue(0 <= int(row["final_read_ms"]) < 5000)
            self.assertGreaterEqual(int(row["from_close_ms"]) - int(row["final_read_ms"]),
                                    3200 * (2 if int(row["break_after"]) else 1))

    def test_short_packets(self):
        rows = recorded("short-gateway")
        self.assertEqual(len(rows), 41)
        counts = Counter()
        for r in rows:
            self.assertEqual(int(r["expected_bytes"]), int(r["received_bytes"]) + 1)
            self.assertEqual(int(r["remaining_bytes"]) + int(r["prefix_bytes"]),
                             int(r["received_bytes"]))
            self.assertEqual(r["old_endpoints"], "0")
            self.assertGreaterEqual(int(r["first_try_ms"]), int(r["retry_ms"]))
            busy = r["policy"] == "keep" and r["reader"] == "channel" and r["action"] == "close"
            result = "busy" if busy else ("old" if r["policy"] == "duplicate" else "fresh")
            self.assertEqual(r["result"], result)
            self.assertEqual(r["after_extra"], "fresh" if busy else "-")
            self.assertEqual(int(r["refusals"]), int(r["attempts"]) if busy else 0)
            counts[(r["policy"],result)] += 1
        self.assertEqual(counts, {("keep","busy"):7, ("keep","fresh"):26,
                                  ("duplicate","old"):4, ("replace","fresh"):4})

    def test_versions_on_same_schedules(self):
        fields = ("reader", "expected_bytes", "received_bytes", "prefix_bytes",
                  "remaining_bytes", "action", "retry_ms", "policy", "attempts",
                  "old_endpoints", "result", "after_extra", "refusals")
        original = recorded("short-gateway")
        current = recorded("short-gateway301")
        self.assertEqual(len({tuple(r[k] for k in fields[:9]) for r in original}), 41)
        self.assertCountEqual([tuple(r[k] for k in fields) for r in original],
                              [tuple(r[k] for k in fields) for r in current])
        for row in current:
            self.assertGreaterEqual(int(row["first_try_ms"]), int(row["retry_ms"]))

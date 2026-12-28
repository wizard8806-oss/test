"""Regression tests for the combined filter and reconnect trial. No I/O to devices."""
import csv
from dataclasses import replace
from pathlib import Path
from collections import Counter
import unittest

from oshsky_gateway_lab.build_late_profiles import projected_blocks
from oshsky_gateway_lab.combined import frame_trial, old_after_retry, replay, windows
from oshsky_gateway_lab.combined_client import SIZES, query
from test_oshsky_zero_stream import request


class Combined(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.events = windows()

    def test_recorded_intervals_and_profile(self):
        self.assertEqual(tuple(5 + 2 * n for _, n in projected_blocks("pulse_mask")), SIZES)
        for i, n in enumerate(SIZES, 1):
            self.assertEqual(query(i), request((n - 5) // 2, 100 + i * 32))
        self.assertEqual([w.case for w in self.events], list(range(1, 12)))
        self.assertEqual(sum(w.counter_gap_ms for w in self.events), 207972)
        self.assertEqual([w.after_single_ms for w in self.events],
                         [267, 282, 236, 312, 250, 172, 297, 204, 211, 227, 90])
        self.assertEqual(sum(bool(w.extra_ms) for w in self.events), 6)
        for w in self.events:
            self.assertGreater(w.counter_gap_ms, 15000)
            self.assertLess(w.counter_gap_ms - 7000, 15000)
        with self.assertRaises(ValueError):
            replace(self.events[0], before_ms=self.events[0].before_ms + 1)

    def test_corrupt_frames_and_duplicate_sources(self):
        for unique in (True, False):
            fresh, wrong, same, corrupt = [], 0, [], 0
            for w in self.events:
                # Truth labels are only used to count decisions. Neither putative
                # source (other request / previous cycle) is known to the filter.
                if frame_trial(w, w.position, unique=unique):
                    fresh.append(w.case)
                for source in range(1, 19):
                    if frame_trial(w, source, unique=unique):
                        if source == w.position:
                            same.append(w.case)
                        else:
                            wrong += 1
                corrupt += frame_trial(w, w.position, unique=unique, corrupt=True)
            self.assertEqual(fresh, [1, 5, 8, 9, 11] if unique else list(range(1, 12)))
            self.assertEqual(fresh, same)
            self.assertEqual(wrong, 0 if unique else 10)
            self.assertEqual(corrupt, 0)

    def test_reconnect_boundaries(self):
        for seconds in (3, 10):
            counts = Counter()
            for w in self.events:
                start = seconds * 1000
                self.assertEqual(old_after_retry(w, seconds, 1, start - 1), "fresh")
                self.assertEqual(old_after_retry(w, seconds, 1, start), "stale_accepted")
                self.assertEqual(old_after_retry(w, seconds, 1, start + 318), "stale_accepted")
                self.assertEqual(old_after_retry(w, seconds, 1, start + 320), "fresh")
                counts[old_after_retry(w, seconds, w.position, start + 150)] += 1
                self.assertEqual(old_after_retry(w, seconds, 1, 3150),
                                 "stale_accepted" if seconds == 3 else "fresh")
            self.assertEqual(counts, {"stale_rejected": 10, "stale_accepted": 1})

    def test_timer_only_applies_after_failure(self):
        for w in self.events:
            self.assertEqual(replay(w, 3), replay(w, 10))
            self.assertLess(replay(w, 3), 15000)
            for fault in ("crc", "silence"):
                self.assertEqual(replay(w, 10, fault) - replay(w, 3, fault), 7000)
            self.assertEqual(replay(w, 3, "silence") - replay(w, 3, "crc"), 5000 - w.payload_ms)
            if not w.extra_ms:
                self.assertEqual(replay(w, 3, extra=2), replay(w, 3))
            for byte in (0, 1, 2):
                self.assertGreaterEqual(replay(w, 3, extra=byte), replay(w, 3))
        with self.assertRaises(ValueError):
            replay(self.events[0], 1)

    def test_extra_bytes_and_slow_scan(self):
        # Treat unrecorded byte values as alternatives, never as observed zeros.
        self.assertEqual([w.case for w in self.events if w.extra_ms], [2, 3, 4, 6, 8, 11])
        for kind in ("fresh", "crc"):
            affected = []
            for w in self.events:
                if w.extra_ms:
                    intervals = {replay(w, 3, kind, extra=b) for b in range(256)}
                    if max(intervals) > 15000:
                        affected.append(w.case)
            self.assertEqual(affected, [2, 8] if kind == "crc" else [])
        self.assertEqual([w.case for w in self.events if replay(w, 3, "crc", normal_ms=400) > 15000], [8, 9])
        self.assertEqual(sum(replay(w, 3, "silence") > 15000 for w in self.events), 8)

    def test_clocked_gateway_records(self):
        path = Path(__file__).resolve().parents[1] / "docs/reports/oshsky-combined-gateway-20261229.csv"
        with path.open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        expected = {(i, kind, t) for i in range(1, 12)
                    for kind, t in (("fresh", 3), ("cycle", 3), ("crc", 3), ("crc", 10))}
        expected.update((i, kind, t) for i, kind in [(1, "late"), (5, "late"), (1, "cross"), (5, "fixed")]
                        for t in (3, 10))
        for r in rows:
            i, kind, t = int(r["case"]), r["scenario"], int(r["delay_s"])
            expected.remove((i, kind, t))
            w = self.events[i-1]
            self.assertEqual([int(r[k]) for k in ("position", "first_target_ms", "gap_target_ms")],
                             [w.position, w.first_ms, w.after_single_ms])
            self.assertEqual(int(r["first_ms"]) + int(r["gap_ms"]), int(r["decision_ms"]))
            self.assertLess(abs(int(r["gap_ms"]) - w.after_single_ms), 75)
            if kind in ("crc", "fixed", "late", "cross"):
                self.assertTrue(0 <= int(r["retry_wait_ms"]) - 1000*t < 200)
            else:
                self.assertFalse(r["retry_wait_ms"])
            if kind == "fresh" or kind == "crc" or (kind == "fixed" and t == 10):
                self.assertEqual(r["outcome"], "fresh")
                predicted = replay(w, t, "fresh" if kind == "fresh" else "crc")
                observed = w.before_ms + int(r["to_counter_ms"])
                self.assertLess(abs(observed - predicted), 450)
            else:
                self.assertFalse(r["to_counter_ms"])
                self.assertEqual(r["outcome"], "stale_rejected" if (kind, i) == ("late", 1)
                                 else "stale_accepted")
        self.assertFalse(expected)


if __name__ == "__main__":
    unittest.main()

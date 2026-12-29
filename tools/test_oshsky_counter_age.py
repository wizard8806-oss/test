"""Offline checks against known timing examples and synthetic recorder output."""
import csv
from datetime import datetime, timedelta
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest

from oshsky_counter_age import compare, continuous, good_receives, rx_profile, summarize
from oshsky_link_windows import HEADERS
from oshsky_shared_delays import Span


class Age(unittest.TestCase):
    def test_replay_shared_windows(self):
        # Milliseconds relative to the earlier start, see the reports of 29 Dec.
        for a, b, expected in [
            ([0, 124363], [861, 64093, 124850], 93502),
            ([0, 94827, 245499], [407, 207736], 177329),
            ([0, 24384], [4612, 27219], 4772),
        ]:
            with self.subTest(a=a):
                self.assertEqual(compare(a, b)["both_ms"], expected)

    def test_refresh_splits_other_gap_and_multiple_zeros_count_once(self):
        s = compare([0, 90000], [0, 40000, 90000], [8000, 8100, 54000])
        self.assertEqual((s["both_ms"], s["kut_only_ms"], s["fresh_both_ms"]), (60000, 15000, 15000))
        self.assertEqual(s["kut_only_in_zero_intervals_ms"], 15000)
        self.assertEqual((s["kut_joint_ge_1s"], s["bench_joint_ge_1s"]), (1, 2))

    def test_only_measured_common_time_not_restarting_clock_at_trim(self):
        s = compare([0, 45000], [24000, 34000, 40000, 55000])
        self.assertEqual((s["window_ms"], s["kut_only_ms"]), (21000, 21000))
        self.assertEqual(s["bench_spans"], 0)

    def test_exact_threshold_touch_and_short_overlap(self):
        s = compare([0, 15000, 30999], [0, 30999], [15000, 30999])
        self.assertEqual(s["both_ms"], 999)
        self.assertEqual(s["kut_joint_ge_1s"], 0)
        self.assertEqual(s["kut_spans"], 1)
        s = compare([0, 15001, 23000], [0, 10000, 23000], [0, 15001])
        self.assertEqual(s["kut_only_ms"], 1)
        self.assertEqual(s["kut_only_in_zero_intervals_ms"], 0)

    def test_invalid_input_or_no_overlap(self):
        for a in [[], [1], [1, 1], [4, 1], [8, 9]]:
            with self.assertRaises(ValueError):
                compare(a, [0, 8])

    def test_check_against_independent_millisecond_grid(self):
        rnd = Random(41)
        for _ in range(200):
            a, b = [sorted(rnd.sample(range(150), 12)) for _ in range(2)]
            got = compare(a, b, limit_ms=15)
            counts = [0] * 4
            for t in range(max(a[0], b[0]), min(a[-1], b[-1])):
                x, y = (t - max(n for n in seq if n <= t) >= 15 for seq in (a, b))
                counts[x + 2*y] += 1
            self.assertEqual([got[key] for key in ("fresh_both_ms", "kut_only_ms", "bench_only_ms", "both_ms")],
                             counts)

    def test_observation_breaks_and_missing_reads(self):
        base = datetime(2000, 1, 1)
        samples = [(base + timedelta(seconds=n), [status]) for n, status in
                   [(0, "READ"), (4, "READ"), (10, "READ"), (12, "UNREADABLE"),
                    (14, "READ"), (16, ""), (18, "READ"), (20, "EMPTY"), (21, "READ")]]
        self.assertEqual(list(continuous(samples)), [(0, 4000), (14000, 18000)])

    def test_recent_receives_are_merged_clipped_and_not_duplicated(self):
        streams = [(0, 30000, [12000, 15000, 15000, 18000]), (0, 30000, [21000, 30000])]
        result = compare([0, 30000], [0, 30000], streams=streams)
        for n, expected in [(5, (2000, 6000, 3000, 4000)), (10, (7000, 6000, 2000, 0))]:
            out = [result[f"joint_rx_{n}s_{key}_ms"] for key in ("both", "kut_only", "bench_only", "neither")]
            self.assertEqual(tuple(out), expected)

    def test_no_inference_from_incomplete_link_coverage(self):
        for partial in [(0, 29999, []), (5001, 30000, [])]:
            with self.assertRaises(ValueError):
                compare([0, 30000], [0, 30000], streams=[(0, 30000, []), partial])

    def test_random_recent_coverage_against_grid(self):
        rnd = Random(452)
        spans = [Span(12, 50, "joint"), Span(54, 96, "joint")]
        for _ in range(200):
            streams = [(0, 100, sorted(rnd.choices(range(100), k=rnd.randint(0, 35)))) for _ in range(2)]
            horizon = rnd.randint(1, 10)
            got = rx_profile(spans, streams, horizon)
            counts = [0] * 4
            for span in spans:
                for t in range(span.tx, span.end):
                    x, y = (any(t - horizon < p <= t for p in stamps) for _, _, stamps in streams)
                    counts[x + 2*y] += 1
            self.assertEqual(counts, [got[k] for k in ("neither", "kut_only", "bench_only", "both")])

    def test_only_crc_checked_receives_from_complete_rows(self):
        with TemporaryDirectory() as folder:
            f = Path(folder) / "Link.csv"
            f.write_text(";".join(HEADERS["Link"]) + "\n" +
                         "".join(f"2000-01-01 00:00:0{i};{row}\n" for i, row in enumerate(
                             ("Tx;8;OK", "Rx;1;INVALID", "Rx;13;OK", "Rx;13;INVALID", "ERR;;"))) +
                         "2000-01-01 00:00:05;Rx;7;OK", encoding="utf-8-sig")
            self.assertEqual(good_receives(f), (0, 4000, [2000]))

    def test_files_no_bridge_over_restart_and_no_stale_tail(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)
            for name in ("Pump2", "Bench", "Service", "Recovery"):
                with (path / (name + ".csv")).open("w", encoding="utf-8-sig", newline="") as f:
                    writer = csv.DictWriter(f, fieldnames=HEADERS[name], delimiter=";")
                    writer.writeheader()
                    def at(s):
                        return str(datetime(2026, 12, 29, 23, 59, 55) + timedelta(seconds=s))
                    if name == "Service":
                        for n in range(0, 82, 2):
                            writer.writerow({HEADERS[name][0]: at(n), HEADERS[name][1]:
                                             "EMPTY" if n == 40 else "READ" if n % 8 == 0 else ""})
                    elif name == "Recovery":
                        for t, event in [(1, "single_nonzero"), (10, "single_unknown"), (55, "single_zero")]:
                            writer.writerow(dict(Time=at(t), Branch="kut", Event=event))
                    elif name == "Pump2":
                        for n, val in [(0, 65535), (3, ""), (14, 65535), (25, 0), (48, 10), (68, 30)]:
                            writer.writerow(dict(Time=at(n), PLC=val))
                        f.write("unfinished")
                    else:
                        for n in (0, 12, 25, 48, 60, 68):
                            writer.writerow(dict(Time=at(n), PLC=n))
            result = summarize(path)
            self.assertEqual(len(result["windows"]), 2)
            s = result["totals"]
            self.assertEqual(s["window_ms"], 45000)
            self.assertEqual(s["kut_only_ms"], 15000)
            self.assertEqual(s["kut_only_in_zero_intervals_ms"], 5000)

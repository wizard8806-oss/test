"""Offline regressions for the Main event timing report."""
from io import StringIO
from pathlib import Path
from statistics import median
import csv
import unittest

from analyze_oshsky_gateway_gaps import PROFILE, analyze, events


INTERVALS = (Path(__file__).resolve().parents[1] / "docs/reports/assets"
             / "oshsky-antenna-50684ff/intervals")


def report(rows, **options):
    return analyze(StringIO("ms,event,bytes\n" + "\n".join(rows)), **options)


def cycles(count=2, middle=15):
    # Start and end mid-period. 18 replies per pattern when middle == 15.
    sizes = [25, 45, 13] + [7] * middle
    ms = 0
    for size in sizes * count + sizes[:3]:
        yield f"{ms},tx,8"
        ms += 300
        yield f"{ms},rx,{size}"
        ms += 1100 if size == 45 else 20


class GatewayTests(unittest.TestCase):
    def test_interruption_profile_is_the_archived_sequence(self):
        path = (Path(__file__).resolve().parents[1] / "docs/reports/assets"
                / "oshsky-antenna-50684ff/replay/fc03.csv")
        with path.open(encoding="utf-8-sig") as stream:
            base = [row for row in csv.DictReader(stream) if row["scheme"] == "base"]
        self.assertEqual(tuple(5+2*int(row["words"]) for row in base[:18]), PROFILE)
        self.assertEqual([int(row["pdu"]) for row in base[:18] if int(row["words"]) == 17], [2840])

    def test_december_27_delays_preserve_separate_receives(self):
        # Reconstruct only the timing and lengths. Earlier packets are synthetic.
        for pos, gap, sizes, parts in (
            (4, 11101, 57, [(149, 1), (309, 57), (789, 1), (1013, 1)]),
            (14, 10742, 9, [(276, 8), (5436, 1)]),
            (1, 10917, 13, [(65, 1), (327, 13)]),
        ):
            with self.subTest(position=pos):
                previous = PROFILE[pos-1:] + PROFILE[:pos-1]
                rows = []
                for i, size in enumerate(previous):
                    rows.extend([f"{300*i},tx,8", f"{300*i+250},rx,{size}"])
                rows += ["5400,tx,8", *(f"{5400+t},rx,{n}" for t,n in parts), f"{5400+gap},tx,8"]
                result = report(rows, include_interruptions=True)["interruptions"]
                self.assertEqual(result["single_bytes"], sum(n == 1 for _, n in parts))
                self.assertEqual(result["pauses_ge_5s"], [{
                    "start_ms":5400, "gap_ms":gap, "candidate_position":pos, "expected_bytes":sizes,
                    "receives":[{"after_ms":t,"bytes":n} for t,n in parts]}])
                for incomplete in (rows[2:], rows[:10]+["1499,break,"]+rows[10:]):
                    data = report(incomplete, include_interruptions=True)["interruptions"]
                    self.assertIsNone(data["pauses_ge_5s"][0]["candidate_position"])

    def test_counter_size_intervals_and_session_boundaries(self):
        rows = ["0,rx,39", "3500,tx,8", "3649,rx,1", "3809,rx,57", "14601,tx,8",
                "19462,rx,39", "19463,break,", "60000,rx,39", "75000,rx,39", "89999,rx,39"]
        self.assertNotIn("interruptions", report(rows))
        result = report(rows, include_interruptions=True)["interruptions"]
        self.assertEqual(result["rx39_intervals"], 3)
        self.assertEqual([gap["gap_ms"] for gap in result["rx39_gaps_ge_15s"]], [19462, 15000])
        self.assertEqual(len(result["pauses_ge_5s"]), 1)
        self.assertIsNone(result["pauses_ge_5s"][0]["expected_bytes"])

    def test_published_december_4_excerpt_with_open_edges(self):
        # Relative to the 20:54:50.250 UTC response. No complete period here.
        result = report(["0,rx,45", "6585,tx,8", "6849,rx,13", "6880,tx,8"])
        self.assertEqual(result["tx_to_rx"]["sum_ms"], 264)
        self.assertEqual(result["rx_to_tx"]["n"], 2)
        self.assertEqual(result["rx_to_tx"]["max_ms"], 6585)
        self.assertEqual(result["rx_to_tx"]["ge_5000_ms"], 1)
        self.assertEqual(result["waits_outside_periods"], 2)
        self.assertEqual(result["period_18"], {"n": 0})

    def test_repeated_pattern_splits_elapsed_time_once(self):
        result = report(cycles())
        self.assertEqual(result["period_18"]["n"], 2)
        self.assertEqual(result["after_45_in_period"]["ge_1000_ms"], 2)
        self.assertEqual(result["other_17_in_period"]["n"], 34)
        self.assertEqual(result["other_17_in_period"]["max_ms"], 20)
        self.assertEqual(result["waits_outside_periods"], 2)
        self.assertEqual(result["periods"][0], {
            "start_ms": 620, "elapsed_ms": 6840, "responses_ms": 5400,
            "after_45_ms": 1100, "other_waits_ms": 340})
        self.assertEqual(result["periods"][1]["start_ms"], 7460)

    def test_quantile_cutoff_can_move_with_the_same_two_gap_lengths(self):
        # Illustration only. These are not recovered December 15 data.
        for n, slow, expected in [(134, 7, 257), (154, 9, 1062)]:
            rows, ms = [], 0
            for i in range(n):
                rows.append(f"{ms},rx,13")
                ms += 1062 if i < slow else 257
                rows.append(f"{ms},tx,8")
                ms += 300
            result = report(rows)
            self.assertEqual(result["tx_to_rx"]["n"], n - 1)
            self.assertEqual(result["rx_to_tx"]["p95_ms"], expected)
            self.assertEqual(result["rx_to_tx"]["ge_1000_ms"], slow)

    def test_session_boundaries_and_missing_directions(self):
        result = report(["0,rx,13", "10,break,", "5000,tx,8", "5005,tx,8",
                         "5205,rx,25", "5206,rx,13", "5226,tx,8"])
        self.assertEqual((result["breaks"], result["repeated_directions"]), (1, 2))
        self.assertEqual(result["tx_to_rx"]["sum_ms"], 200)
        self.assertEqual(result["rx_to_tx"]["sum_ms"], 20)
        rows = list(cycles(1))
        rows.insert(11, "2800,break,")
        self.assertEqual(report(rows)["periods"], [])

    def test_missing_or_incompatible_sizes_do_not_make_a_period(self):
        for size in ["", "5", "64", "119"]:
            rows = list(cycles(1))
            rows[11] = rows[11].rsplit(",", 1)[0] + "," + size
            result = report(rows)
            self.assertEqual(result["periods"], [])
            self.assertEqual(result["tx_to_rx"]["n"], 21)
        self.assertEqual(report(cycles(middle=14))["periods"], [])

    def test_reject_invalid_input(self):
        for rows in [[], ["0,break,"], ["10,tx,8", "9,rx,45"], ["1,break,2"],
                     ["0,rx,-2"], ["-1,rx,25"], ["1,other,3"], ["1,tx,8,extra"]]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                report(rows)
        with self.assertRaises(ValueError):
            analyze(StringIO("missing header"))

    def test_same_position_requires_identical_adjacent_patterns(self):
        rows = list(cycles(2))
        self.assertNotIn("cadence", report(rows))
        result = report(rows, include_cadence=True)["cadence"]
        self.assertEqual(result["adjacent_matching_periods"], 1)
        self.assertEqual([r["max_ms"] for r in result["same_position"]], [6840] * 18)
        self.assertEqual(result["sliding_rx_spans"][17]["n"], 21)
        rows[11] = rows[11].rsplit(",", 1)[0] + ",9"
        result = report(rows, include_cadence=True)["cadence"]
        self.assertEqual(result["adjacent_matching_periods"], 0)
        self.assertTrue(all(r["n"] == 0 for r in result["same_position"]))
        rows = list(cycles(3))
        rows[49] = rows[49].rsplit(",", 1)[0] + ","
        self.assertEqual(report(rows, include_cadence=True)["cadence"]["adjacent_matching_periods"], 0)

    def test_sliding_spans_exclude_session_gaps_and_count_threshold_exactly(self):
        rows = ["0,rx,13", "1,tx,8", "10000,rx,7", "10500,tx,8", "15000,rx,7",
                "15001,break,", "70000,rx,7", "70010,tx,8", "70100,rx,7"]
        spans = report(rows, include_cadence=True)["cadence"]["sliding_rx_spans"]
        self.assertEqual((spans[0]["n"], spans[0]["over_10000_ms"]), (3, 0))
        self.assertEqual((spans[1]["n"], spans[1]["ge_15000_ms"]), (1, 1))
        self.assertEqual(spans[2]["n"], 0)

    def test_december_15_control_positions_and_long_responses(self):
        with (INTERVALS / "control.csv").open(encoding="utf-8-sig") as stream:
            result = analyze(stream, include_cadence=True)
        self.assertEqual(result["tx_to_rx"]["ge_1000_ms"], 8)
        worst = max(result["periods"], key=lambda p: p["elapsed_ms"])
        self.assertEqual((worst["responses_ms"], worst["elapsed_ms"]), (19768, 21401))
        timing = result["cadence"]
        self.assertEqual(timing["adjacent_matching_periods"], 120)
        self.assertEqual([r["ge_15000_ms"] for r in timing["same_position"]], [1] * 18)
        self.assertEqual(min(r["max_ms"] for r in timing["same_position"]), 15179)
        self.assertEqual([r["max_ms"] for r in timing["sliding_rx_spans"][8:10]], [14464, 15434])

    def test_old_pressure_can_expire_before_the_cycle_is_complete(self):
        # Assume the archived 18-block order. The capture contains lengths
        # and times, no payloads or confirmation of publication by a client.
        with (INTERVALS.parent / "replay/fc03.csv").open(encoding="utf-8-sig") as stream:
            plan = [(int(r["pdu"]), int(r["words"])) for r in csv.DictReader(stream)
                    if r["scheme"] == "base" and r["batch"] == "1"]
        self.assertEqual(tuple(5 + 2 * words for _, words in plan), PROFILE)
        position, = [i for i, (pdu, words) in enumerate(plan) if pdu <= 2302 < pdu + words]
        with (INTERVALS / "control.csv").open(encoding="utf-8-sig") as stream:
            wire = list(events(stream))
        self.assertTrue(all(e.kind == "tx" and e.size == 8 for e in wire[::2]))
        replies = wire[1::2]
        self.assertTrue(all(r.kind == "rx" and r.size == PROFILE[i % len(plan)]
                            for i, r in enumerate(replies)))
        complete = len(replies) // len(plan)
        blocks = [replies[i * len(plan):(i + 1) * len(plan)] for i in range(complete)]
        pressure = [b[position].ms for b in blocks]
        gaps = [b - a for a, b in zip(pressure, pressure[1:])]
        at_end = [b[-1].ms - b[position].ms for b in blocks]
        self.assertEqual((complete, len(gaps), median(gaps), max(gaps)), (122, 121, 7134, 19850))
        self.assertEqual([age for age in at_end if age > 15000], [16124])
        self.assertEqual(gaps[at_end.index(max(at_end))], 19850)

    def test_service_age_and_main_activity_are_distinct(self):
        # The archived CSV clocks share an origin. Only count adjacent
        # transmissions and receptions entirely inside each observed window.
        with (INTERVALS / "service-status.csv").open(encoding="utf-8-sig") as stream:
            service = list(csv.DictReader(stream))
        with (INTERVALS / "control.csv").open(encoding="utf-8-sig") as stream:
            wire = list(events(stream))
        with (INTERVALS / "cache.csv").open(encoding="utf-8-sig") as stream:
            cache = list(csv.DictReader(stream))
        for start, end, status, observations, pairs in [
            (250924, 283526, "MODEM_TIMEOUT_CMD131", 33, 83),
            (677196, 687362, "OK", 11, 23),
        ]:
            with self.subTest(start=start):
                rows = [r for r in service if start <= int(r["ms"]) <= end]
                stamps = [int(r["ms"]) for r in rows]
                self.assertEqual((stamps[0], stamps[-1], len(rows)), (start, end, observations))
                self.assertTrue(all(0 < b-a <= 1071 for a, b in zip(stamps, stamps[1:])))
                self.assertEqual({r["status"] for r in rows}, {status})
                if status == "OK":
                    self.assertEqual({int(r["ms"])-int(r["age_ms"]) for r in rows}, {661834})
                    self.assertGreater(int(rows[0]["age_ms"]), 15000)
                window = [r for r in cache if start <= int(r["ms"]) <= end]
                self.assertTrue(window)
                self.assertTrue(all(int(r["good"]) == 117 and int(r["max_age_ms"]) <= 15000
                                    for r in window))
                self.assertEqual(sum(start <= a.ms <= b.ms <= end and
                                     a.kind == "tx" and b.kind == "rx"
                                     for a, b in zip(wire, wire[1:])), pairs)

    def test_archived_45_byte_timings_exceed_remaining_67_ms(self):
        # Length alone does not establish the register range or CRC.
        with (INTERVALS / "control.csv").open(encoding="utf-8-sig") as stream:
            wire = list(events(stream))
        times = [b.ms-a.ms for a, b in zip(wire, wire[1:])
                 if (a.kind, a.size, b.kind, b.size) == ("tx", 8, "rx", 45)]
        self.assertEqual((len(times), min(times), median(times), max(times)), (245, 261, 311, 724))
        remaining_ms = 12_000 - 11_933  # Service sample 11:44:38, send 11:44:49.933
        self.assertLess(remaining_ms, min(times))


if __name__ == "__main__":
    unittest.main()

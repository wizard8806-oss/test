"""Offline regressions for the Main event timing report."""
from io import StringIO
import unittest

from analyze_oshsky_gateway_gaps import analyze


def report(rows):
    return analyze(StringIO("ms,event,bytes\n" + "\n".join(rows)))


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


if __name__ == "__main__":
    unittest.main()

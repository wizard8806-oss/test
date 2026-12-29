"""Two synthetic MasterOPC branches. No access to station logs."""
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from oshsky_shared_delays import Span, attempts, bounds, overlaps, summarize


def tx(ms):
    return ms, "Tx", 8, "OK"


def rx(ms, size=13, check="OK"):
    return ms, "Rx", size, check


def error(ms):
    return ms, "ERR", None, ""


class SharedDelays(unittest.TestCase):
    def test_silence_needs_error_and_complete_five_seconds(self):
        rows = [tx(0), error(4000), tx(4999), error(9000), error(9999),
                tx(9999), tx(18000), error(23000)]
        self.assertEqual(attempts(rows), [Span(4999, 9999, "silent")])

    def test_invalid_transmission_breaks_continuity(self):
        for size, check in ((7, "OK"), (8, "INVALID"), (None, "")):
            with self.subTest(size=size, check=check):
                rows = [tx(100), error(5200), (5400, "Tx", size, check),
                        error(10600), tx(10700), error(15800), tx(15900)]
                self.assertEqual(attempts(rows), [Span(10700, 15900, "silent")])

    def test_isolated_byte_is_separate_even_without_error(self):
        rows = [tx(0), rx(15, 1, "INVALID"), tx(30), rx(100, 1, "INVALID"),
                error(10400), tx(10420)]
        self.assertEqual(attempts(rows),
                         [Span(0, 30, "single"), Span(30, 10420, "single")])

    def test_late_reply_and_idle_time_have_distinct_boundaries(self):
        rows = [tx(0), rx(999), tx(5998), rx(6998, 5), tx(11998),
                rx(12200), tx(17200)]
        self.assertEqual(attempts(rows), [Span(5998, 6998, "slow"),
                                         Span(6998, 11998, "idle"),
                                         Span(12200, 17200, "idle")])

    def test_rejected_or_multiple_receives_are_not_silence(self):
        for middle in ([rx(2000, 4)], [rx(2000, 13, "INVALID")],
                       [rx(2000), error(5000)], [rx(2000), rx(2100)],
                       [rx(10, 1, "INVALID"), rx(2000), error(6000)]):
            with self.subTest(middle=middle):
                self.assertEqual(attempts([tx(0), *middle, tx(10000)]), [])

    def test_both_edges_need_transmissions(self):
        self.assertEqual(attempts([rx(100), error(1000), tx(9000), rx(12500)]), [])
        self.assertEqual(attempts([tx(0), rx(1, 1, "INVALID")]), [])
        self.assertEqual(attempts([]), [])

    def test_touching_spans_and_empty_branch_do_not_overlap(self):
        a = [Span(0, 5000, "silent")]
        b = [Span(5000, 6500, "slow")]
        for left, right in ((a, b), (b, a), ([], a), (a, []), ([], [])):
            self.assertEqual(list(overlaps(left, right)), [])

    def test_common_silence_and_partial_overlap_with_two_reads(self):
        a = attempts([tx(0), error(15000), tx(15100), rx(16300), tx(16400)])
        b = attempts([tx(200), error(6000), tx(7000), error(14900),
                      tx(15100), rx(16300), tx(16400)])
        expected = [(a[0], b[0], 6800), (a[0], b[1], 8100), (a[1], b[2], 1200)]
        self.assertEqual(list(overlaps(a, b)), expected)
        self.assertEqual(list(overlaps(b, a)), [(y, x, ms) for x, y, ms in expected])


class PairBounds(unittest.TestCase):
    span = Span(850, 5400, "silent")
    samples = [0, 1000, 2000, 3000, 4000, 5000, 6000]
    states = ["PAIR", "PAIR", "NONE", "NONE", "NONE", "PAIR", "PAIR"]

    def test_disappearance_and_return_are_bracketed_relative_to_tx(self):
        self.assertEqual(bounds(self.span, self.samples, self.states),
                         (150, 1150, 3150, 4150))

    def test_missing_samples_or_two_disappearances_are_ambiguous(self):
        for middle in ("PAIR", "TRANSITION", "OWNER_CHANGED", "MULTIPLE"):
            states = self.states.copy()
            states[3] = middle
            self.assertIsNone(bounds(self.span, self.samples, states))
        for excluded in (0, 3, 6):
            samples, states = self.samples.copy(), self.states.copy()
            del samples[excluded], states[excluded]
            self.assertIsNone(bounds(self.span, samples, states))
        self.assertIsNone(bounds(self.span, self.samples, ["PAIR"] * 7))


def stamp(ms):
    return (datetime(2026, 1, 1) + timedelta(milliseconds=ms)).isoformat(
        " ", timespec="milliseconds")


class SavedTables(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.day, self.paired = Path(tmp.name, "events"), Path(tmp.name, "pairs")
        self.day.mkdir()
        self.paired.mkdir()
        self.log("Link.csv", [tx(0), rx(300), tx(1000), error(8550),
                              tx(9000), rx(10300), tx(11000)])
        self.log("BenchLink.csv", [tx(0), rx(250), tx(1200), error(8450),
                                   tx(9200), rx(9550), tx(11000)])
        self.pairs = self.paired / "Pairs.csv"
        rows = ["wall_ms;read_ms;kut_state;kut_client;kut_gateway;kut_tw;kut_generation;"
                "bench_state;bench_client;bench_gateway;bench_tw;bench_generation"]
        for ms in range(0, 11001, 1000):
            if 5000 <= ms < 9000:
                state = "NONE;-;-;1;0"
            else:
                state = "PAIR;ESTABLISHED;ESTABLISHED;0;" + ("1" if ms < 5000 else "2")
            rows.append(f"{stamp(ms)};1;{state};{state}")
        self.pairs.write_bytes(("\r\n".join(rows) + "\r\n").encode("utf-8-sig"))

    def log(self, name, events):
        rows = ["Время ПК;Событие;Байт;CRC"]
        for ms, kind, size, check in events:
            rows.append(f"{stamp(ms)};{kind};{size or ''};{check}")
        (self.day / name).write_bytes(("\r\n".join(rows) + "\r\n").encode("utf-8-sig"))

    def test_overlapping_timeouts_and_offset_between_branches(self):
        result = summarize(self.day, self.paired)
        self.assertEqual(result["kut"]["counts"], {"silent": 1, "slow": 1})
        self.assertEqual(result["bench"]["counts"], {"silent": 1})
        self.assertEqual(result["kut"]["silent_tx_to_tx_ms"], [1, 8000, 8000, 8000])
        self.assertEqual(result["kut"]["first_absent_ms"], [1, 4000, 4000, 4000])
        self.assertEqual(result["bench"]["restored_ms"], [1, 7800, 7800, 7800])
        self.assertEqual(result["overlap_ge_1s"], {"silent/silent": 1})
        self.assertEqual(result["latest_joint"], [[stamp(1000), 200, 7800]])

    def test_unfinished_trailing_rows_are_ignored_in_all_three_files(self):
        before = summarize(self.day, self.paired)
        for p in (self.pairs, self.day / "Link.csv", self.day / "BenchLink.csv"):
            with p.open("ab") as stream:
                stream.write(b"2026-01-01 00:00:14.000;\xd0")
        self.assertEqual(summarize(self.day, self.paired), before)

    def test_records_outside_common_coverage_are_excluded(self):
        self.log("BenchLink.csv", [tx(1100), rx(1400), tx(1600), rx(1970), tx(10800)])
        result = summarize(self.day, self.paired)
        self.assertEqual((result["from"], result["to"]), (stamp(1100), stamp(10800)))
        self.assertEqual(result["kut"]["counts"], {"slow": 1})
        self.assertEqual(result["silent_overlap_ms"], [0])
        self.assertEqual(result["latest_joint"], [])

    def test_existing_but_nonoverlapping_tables_are_rejected(self):
        self.log("BenchLink.csv", [tx(12000), error(17500), tx(18000)])
        with self.assertRaises(ValueError):
            summarize(self.day, self.paired)

    def test_slow_tcp_snapshot_invalidates_only_pair_bounds(self):
        original = self.pairs.read_bytes()
        sample = stamp(6000).encode()
        for delay in (100, 101):
            self.pairs.write_bytes(original.replace(
                sample + b";1;", sample + f";{delay};".encode()))
            result = summarize(self.day, self.paired)
            self.assertEqual(result["overlap_ge_1s"], {"silent/silent": 1})
            for branch in ("kut", "bench"):
                self.assertEqual(result[branch]["last_pair_ms"][0], int(delay == 100))

    def test_invalid_header_and_unknown_state_are_rejected(self):
        original = self.pairs.read_bytes()
        for source, replacement in ((b"bench_generation", b"kut_generation"),
                                    (b";PAIR;", b";UNKNOWN;")):
            self.pairs.write_bytes(original.replace(source, replacement, 1))
            with self.assertRaises(ValueError):
                summarize(self.day, self.paired)

    def test_clock_reversal_not_reordered(self):
        self.log("Link.csv", [tx(0), error(9000), tx(8000)])
        with self.assertRaises(ValueError):
            summarize(self.day, self.paired)


if __name__ == "__main__":
    unittest.main()

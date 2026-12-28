"""Synthetic inputs for the joint, passive four-file comparison."""
import csv
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from oshsky_link_windows import compare, HEADERS, summary


def t(sec):
    return datetime(2026, 12, 28, 9, 15) + timedelta(seconds=sec)


def interval(seconds=30):
    return [(t(0), 65530), (t(seconds), (65530 + int(seconds)) % 65536)]


def radio(sec):
    stamp = str(int(t(sec).timestamp()))
    return ["READ", "OK", "7", stamp, stamp, "0", "99", "4", "11680"]


class Windows(unittest.TestCase):
    def test_coverage_and_errors_are_not_lost_replies(self):
        tx = ["Tx", "8", "OK"]
        err = ["ERR", "", ""]
        replies = [(t(0), tx), (t(1), tx), (t(1.1), ["Rx", "1", "INVALID"]),
                   (t(1.2), err), (t(1.3), err), (t(11.5), tx),
                   (t(12), ["Rx", "15", "OK"]), (t(30), ["Rx", "17", "OK"])]
        service = [(t(i), radio(4 if i < 20 else 20)) for i in range(4, 30, 4)]
        result = compare(interval(), {t(-2): "positive", t(29): "positive"},
                         [t(0), t(1), t(30)], service, replies)
        gap, = result["gaps"]
        self.assertEqual((gap["bench"], gap["radio"], gap["step"], gap["hz"]), (1, 2, 30, "positive"))
        self.assertEqual(gap["link"], dict(tx=2, tx10=1, tx10_ms=10500, error_lines=2,
                                          rx=2, rx_ok=1, single=1))
        self.assertIsNone(gap["csq"])
        self.assertEqual(gap["mv"], [11680, 11680])
        self.assertFalse(gap["bad_log"])
        self.assertEqual(result["groups"]["positive"]["beyond15"], 15)

    def test_both_edges_and_internal_changes(self):
        for drives, expected in [
            ({0: "zero", 30: "positive"}, "change"),
            ({0: "positive", 17: "zero", 28: "positive"}, "change"),
            ({0: "positive", 1: "unknown", 28: "positive"}, "unknown"),
            ({-15.001: "zero", 30: "zero"}, "unknown"),
            ({-15: "zero", 15: "zero"}, "zero"),
            ({0: "positive", 30.1: "positive"}, "unknown"),
        ]:
            gap, = compare(interval(), {t(i): v for i, v in drives.items()}, [], [], [])["gaps"]
            self.assertEqual(gap["hz"], expected)
            self.assertIsNone(gap["link"])
            self.assertTrue(gap["bad_log"])

    def test_strict_threshold_and_duplicate_clock(self):
        self.assertFalse(compare(interval(15), {}, [], [], [])["gaps"])
        self.assertTrue(compare(interval(15.001), {}, [], [], [])["gaps"])
        with self.assertRaises(ValueError):
            compare(interval(0), {}, [], [], [])

    def test_live_tail_incomplete_line_and_quality(self):
        with TemporaryDirectory() as root:
            folder = Path(root)
            for name, fields in HEADERS.items():
                with (folder / (name+".csv")).open("w", encoding="utf-8-sig", newline="") as stream:
                    out = csv.DictWriter(stream, fieldnames=fields, delimiter=";")
                    out.writeheader()
                    if name == "Pump2":
                        for i, v, q in [(0, 500, 2), (24, 0, 2), (49, 0, 1), (57, 0, 1)]:
                            out.writerow(dict(Time=t(i), Hz2=v, Q2=q, Version=27401))
                            out.writerow(dict(Time=t(i+1), PLC=i+1))
                        stream.write("2026-12")
                    if name == "Bench":
                        out.writerow(dict(Time=t(4), PLC=11))
            data = summary(folder)
            self.assertEqual(data["intervals"], 3)
            self.assertEqual(data["groups"]["unknown"]["over15"], 2)
            self.assertEqual(data["groups"]["zero"]["intervals"], 1)
            self.assertEqual(data["gaps"][0]["bench"], 1)
            src = folder / "Pump2.csv"
            src.write_bytes(src.read_bytes().replace(b"27401", b"27402"))
            self.assertEqual(summary(folder)["groups"]["unknown"]["intervals"], 3)

    def test_measured_tx_bands_exclude_success_and_nonvalidated_requests(self):
        tx, err = ["Tx", "8", "OK"], ["ERR", "", ""]
        events = [(t(0), tx), (t(1), tx), (t(2), err), (t(2.1), tx),
                  (t(3), err), (t(5.6), tx), (t(7), err), (t(10), tx),
                  (t(10.5), ["Rx", "13", "OK"]), (t(11), err), (t(20), tx),
                  (t(21), err), (t(23), ["Tx", "8", "INVALID"]), (t(30), tx)]
        stats = compare(interval(), {}, [], [], events)["gaps"][0]["link"]
        self.assertEqual((stats["tx1_ms"], stats["tx3_ms"], stats["tx_other_ms"]), (1100, 3500, 4400))
        self.assertNotIn("tx10", stats)


if __name__ == "__main__":
    unittest.main()

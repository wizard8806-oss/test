"""Offline checks for the Phone21 display comparisons."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from audit_oshsky_phone_display import FIELDS, audit


class DisplayTest(unittest.TestCase):
    def test_windows_frames(self):
        root = Path(__file__).resolve().parents[1] / "docs/reports/phone21-memory"
        report = audit(root / "run-source.csv", root / "paired-frames.csv")
        self.assertEqual(report["current"], 4)
        self.assertEqual([v["lag_ms"] for v in report["violations"]], [29000, 51000, 123000])
        self.assertEqual(report["max_operator_minus_viewer_ms"], 123000)

    def check_rows(self, lines):
        with TemporaryDirectory() as temp:
            source = Path(temp) / "source.csv"
            frames = Path(temp) / "frames.csv"
            source.write_text("run_id,seq,observed_ms\n"
                              "7,1,1797840816000\n7,2,1797840816000\n"
                              "7,3,1797840830999\n7,4,1797840831000\n", encoding="utf-8-sig")
            frames.write_text(",".join(FIELDS) + "\n" + lines, encoding="utf-8-sig")
            return audit(source, frames)

    def test_boundary_and_measured_time(self):
        result = self.check_rows("tie,7,2,1,0,current\nnear,7,3,1,14,current\n"
                                 "limit,7,4,1,0,current\nshown,7,4,4,15,current\n")
        self.assertEqual([v["frame"] for v in result["violations"]], ["limit", "shown"])

    def test_missing_viewer_is_not_a_fresh_sample(self):
        result = self.check_rows("masked,7,3,,,hidden\ncovered,7,,,,unreadable\n")
        self.assertEqual((result["current"], result["hidden"], result["unreadable"]), (0, 1, 1))
        self.assertIsNone(result["max_operator_minus_viewer_ms"])

    def test_refuse_unreliable_pairs(self):
        for row in ("b,8,1,1,0,current", "a,7,1,1,0,current", "b,7,5,1,0,current",
                    "b,7,1,2,-1,current", "b,7,2,1,0,hidden", "b,7,1,,0,current"):
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.check_rows("a,7,1,1,0,current\n" + row)


if __name__ == "__main__":
    unittest.main()

"""Offline checks for missing observations of the two TEST_ONLY clients."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from audit_oshsky_phone_coverage import FIELDS, coverage


class CoverageTest(unittest.TestCase):
    def read(self, *rows):
        with TemporaryDirectory() as temp:
            file = Path(temp) / "capture.csv"
            file.write_text(",".join(FIELDS) + "\n" + "".join(
                f"{n},2026-12-21T10:00:00,{time},20,9,{viewer}\n"
                for n, (time, viewer) in enumerate(rows)), encoding="utf-8-sig")
            return coverage(file)

    def test_recovery_windows(self):
        data = Path(__file__).resolve().parents[1] / "docs/reports/phone21-recovery/desktop-web.csv"
        r = coverage(data)
        self.assertEqual((r["duration_s"], r["frames"], r["paired"]), (1810, 363, 125))
        self.assertEqual((r["unreadable"], r["hidden"]), (237, 1))
        self.assertEqual(r["capture_intervals"], {"max_s": 5.382, "at_least_15s": []})
        self.assertEqual(r["pair_intervals"]["max_s"], 169.999)
        self.assertEqual(len(r["pair_intervals"]["at_least_15s"]), 25)
        self.assertEqual(r["before_first_pair"]["seconds"], 145)
        self.assertEqual(r["after_last_pair"]["seconds"], 245)

    def test_boundary(self):
        r = self.read(("0", "9,0,current"), ("7.5", ",,hidden"), ("15", "9,15,current"))
        self.assertEqual(r["capture_intervals"]["at_least_15s"], [])
        self.assertEqual(r["pair_intervals"]["at_least_15s"],
                         [{"from_frame": 0, "to_frame": 2, "seconds": 15}])

    def test_no_evidence(self):
        r = self.read(("0", ",,hidden"), ("15", ",,unreadable"))
        self.assertTrue(r["no_pairs"])
        self.assertIsNone(r["pair_intervals"]["max_s"])
        self.assertEqual(r["capture_intervals"]["max_s"], 15)

    def test_reject_ambiguous_data(self):
        for bad in [("0", ",,hidden"), ("1", "2,1,hidden"), ("2", ",,current"),
                    ("NaN", "2,1,current"), ("3", "1,-2,current")]:
            with self.subTest(row=bad), self.assertRaises(ValueError):
                self.read(("0", "1,0,current"), bad)


if __name__ == "__main__":
    unittest.main()

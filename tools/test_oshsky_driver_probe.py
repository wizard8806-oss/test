"""Verify the lab request order and the paired cancellation controls."""
import csv
from pathlib import Path
import unittest

from oshsky_gateway_lab.association import SIZES
from oshsky_gateway_lab.build_late_profiles import COMPACT, projected_blocks, tag_specs
from oshsky_gateway_lab.driver_probe import GROUPS, query, size
from oshsky_gateway_lab.zero_stream import ReadStream


class DriverProbe(unittest.TestCase):
    def test_groups_are_the_same_in_both_lab_profiles(self):
        self.assertEqual(GROUPS, projected_blocks("V4"))
        marks = tag_specs(COMPACT)
        ends = {addr + (kind == "uint32") for addr, kind in marks}
        self.assertEqual(len(marks), 31)
        for i, block in enumerate(GROUPS):
            self.assertIn(block[0], dict(marks))
            self.assertIn(sum(block) - 1, ends)
            self.assertEqual(size(i), SIZES[i])
            raw = ReadStream().request(query(i), 0)
            self.assertEqual(raw[:2], b"\x01\x03")
            self.assertEqual((int.from_bytes(raw[2:4], "big"), int.from_bytes(raw[4:6], "big")), block)

    def test_only_unread_closures_stay_busy(self):
        path = Path(__file__).resolve().parents[1] / "docs/reports/oshsky-driver-probe-20261229.csv"
        with path.open(encoding="utf8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        index = {(r["kind"], r["mode"], int(r["wait_ms"]), int(r["cancel_ms"])): r for r in rows}
        self.assertEqual(len(rows), 14)
        self.assertEqual(len(index), len(rows))
        for wait in (3000, 10000):
            for kind, delay, pending in (("clean", 0, 0), ("short", 0, 21),
                                         ("split", 0, 0), ("split", 400, 23)):
                for mode in (("direct",) if kind == "clean" else ("direct", "drain")):
                    row = index[kind, mode, wait, delay]
                    blocked = mode == "direct" and pending > 0
                    self.assertEqual(int(row["pending"]), pending)
                    self.assertEqual(row["discarded"], str(pending) if mode == "drain" else "-")
                    self.assertGreaterEqual(int(row["connected_ms"]), wait)
                    self.assertGreaterEqual(int(row["request_ms"]) - int(row["connected_ms"]),
                                            200 if mode == "drain" else 0)
                    self.assertEqual(int(row["busy"]), int(blocked))
                    self.assertEqual(int(row["forwarded"]), 0 if blocked else 2)
                    self.assertEqual(int(row["marker"]), int(not blocked))
                    self.assertEqual(row["answer_ms"] == "-", blocked)
                    self.assertEqual(row["guard"], "ambiguous" if mode == "drain" else "-")

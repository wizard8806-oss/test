"""Check the continuous simulation against V4 and the signed observation sizes."""
import csv
from pathlib import Path
import re
import unittest

from oshsky_gateway_lab.association import SIZES
from oshsky_gateway_lab.build_late_profiles import projected_blocks
from oshsky_gateway_lab.cycle_client import query
from oshsky_gateway_lab.zero_stream import ReadStream


def results(label):
    path = Path(__file__).resolve().parents[1] / "docs/reports/oshsky-bridge-{}-20261229.csv".format(label)
    with path.open(encoding="utf8", newline="") as source:
        return list(csv.DictReader(source))


class Cycle(unittest.TestCase):
    def test_map_and_group_order(self):
        base = Path(__file__).resolve().parent / "oshsky_gateway_lab"
        text = (base / "NativeWindow.java").read_text(encoding="utf8")
        blocks = tuple((int(a), int(b)) for a, b in re.findall(r"\{(\d+),(\d+)\}", text))
        self.assertEqual(blocks, projected_blocks("V4"))
        self.assertEqual(tuple(2*words+5 for _, words in blocks), SIZES)
        for i, (_, words) in enumerate(blocks):
            raw = ReadStream().request(query(i), 0)
            self.assertEqual(int.from_bytes(raw[4:6], "big"), words)
            self.assertNotEqual(int.from_bytes(raw[2:4], "big"), blocks[i][0])

    def test_native_preparation_is_only_a_rehearsal(self):
        rows = results("native")
        self.assertEqual(len(rows), 22)
        combinations = {(r["fault"], int(r["position"])) for r in rows}
        self.assertEqual(len(combinations), len(rows))
        self.assertEqual(sum(int(r["baseline"]) for r in rows), 524)
        for fault, pos in (("short", 14), ("short", 16), ("short", 8),
                           ("joined", 5), ("joined", 2), ("short", 2)):
            self.assertIn((fault, pos), combinations)
            self.assertIn(("clean", pos), combinations)
        seen = set()
        for row in rows:
            kind, pos = row["fault"], int(row["position"])
            length = SIZES[pos-1]
            self.assertEqual(int(row["baseline"]), 17+pos)
            parts = (int(row["bytes_1"]), int(row["bytes_2"] or "0"))
            seen.add((length, sum(parts)))
            diff = {"short": -1, "old": 0, "clean": 0}.get(kind, 1)
            self.assertEqual(sum(parts), length+diff)
            if kind == "split":
                self.assertEqual(parts, (1, length))
            self.assertGreater(float(row["control2_ms"]), float(row["control1_ms"]))
        self.assertTrue({(7, 6), (9, 8), (41, 40), (57, 56), (9, 10), (57, 58)} <= seen)

    def test_late_response_is_a_counterexample_to_timing_only(self):
        rows = results("cycle")
        self.assertEqual(len(rows), 25)
        failures = {int(r["hold_ms"]) for r in rows if r["challenge"] == "old"}
        self.assertEqual(failures, {0, 500})
        outcomes = dict(badcrc="CRC", short="incomplete", stale="old", clean="new")
        for row in rows:
            self.assertEqual(row["challenge"], outcomes.get(row["fault"], "ambiguous"))
            self.assertEqual(int(row["counter_ms"]) >= 15000, row["hold_ms"] == "500")
            self.assertGreaterEqual(int(row["check_ms"]), 3000 + 200 + 319 + 500)

    def test_every_observed_daytime_pair(self):
        cases = {(int(r["expected"]), int(r["gap_ms"]))
                 for r in results("cycle") if r["fault"] == "zero"}
        self.assertEqual(cases, {(45, 156), (57, 78), (7, 125), (45, 236), (7, 265),
                                 (7, 234), (57, 110), (23, 265), (7, 250), (57, 294), (7, 201)})

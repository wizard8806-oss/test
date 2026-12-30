"""Counterexamples are success criteria for the offline experiment."""
import csv
from pathlib import Path
import unittest

from oshsky_gateway_lab.association import SIZES
from oshsky_gateway_lab.drain_trials import response
from oshsky_gateway_lab.same_size import (
    LABEL, Outstanding, cases, matrix, select_extended, select_rtu,
)


class Provenance(unittest.TestCase):
    def test_same_observation_has_opposite_truth(self):
        # Include timing and the whole frame, even if the reading changed.
        seen = {}
        for size, sent, _, plain, _, truth in cases():
            key = size, sent, tuple(plain)
            seen.setdefault(key, set()).add(truth)
        self.assertEqual(len(seen), len(set(SIZES)) * 2 * 2 * (3 + 4))
        for origins in seen.values():
            self.assertIn(origins, ({"A", "B"}, {"AB", "BA"}))

    def test_aggregate_costs(self):
        rows = matrix()
        self.assertEqual({(r["trials"], r["old"], r["fresh"]) for r in rows.values()},
                         {(1152, 864, 864)})
        self.assertEqual({k: (r["stale"], r["lost"]) for k, r in rows.items()}, {
            "strict": (0, 864), "first": (576, 288), "hold500": (288, 576),
            "changed": (432, 432), "source": (0, 0), "local": (288, 576)})
        self.assertTrue(all(r["delivered"] + r["lost"] == 864 for r in rows.values()))

    def test_every_key_must_be_unique_and_returned_by_source(self):
        key = LABEL.pack(1, 4)
        prev = LABEL.pack(1, 3)
        payload = response(39, 15)
        def pick(*frames):
            return select_extended(39, 0, key, list(enumerate(frames, 319)))
        for wrong in (prev, LABEL.pack(2, 4), b""):
            self.assertIsNone(pick(wrong + payload))
        self.assertEqual(pick(prev + payload, key + payload), 1)
        self.assertEqual(pick(key + payload, prev + payload), 0)
        self.assertIsNone(pick(key + payload, key + payload))
        self.assertIsNone(pick(key + payload[:-1] + bytes([payload[-1] ^ 1])))
        self.assertIsNone(pick(key + response(7, 15)))
        self.assertIsNone(pick(key + payload[:-1]))
        self.assertIsNone(select_extended(39, 0, key, [(5000, key + payload)]))
        # If the old key is reused and only its old reply arrives, it passes.
        self.assertEqual(pick(key + payload), 0)

    def test_later_than_hold(self):
        body = response(13, 80)
        for spacing in (100, 500, 501, 800):
            decisions = select_rtu(13, 0, [(319, body), (319 + spacing, body)], body)
            self.assertEqual(decisions["hold500"], 0 if spacing > 500 else None)
            self.assertIsNone(decisions["strict"])

    def test_stock_gateway_pairs(self):
        self.check_pairs("oshsky-bridge-twins-20261229.csv", ((7, 67), (39, 0), (57, 73)))

    def test_stand_lengths_through_isolated_gateway(self):
        self.check_pairs("oshsky-stand-twins-20261231.csv", ((23, 0), (37, 0), (39, 0)))

    def check_pairs(self, filename, shapes):
        path = Path(__file__).resolve().parents[1] / "docs/reports" / filename
        with path.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        by_key = {(r["fault"], int(r["expected"]), int(r["wait_ms"])): r for r in rows}
        self.assertEqual((len(rows), len(by_key)), (12, 12))
        for size, gap in shapes:
            for wait in (3000, 10000):
                for label in ("twinOld", "twinNew"):
                    row = by_key[label, size, wait]
                    self.assertGreaterEqual(int(row["retry_ms"]), wait)
                    self.assertEqual((row["first"], row["received"], row["forwarded"]),
                                     ("timeout", "0", "1"))
                    self.assertEqual((row["follow"], row["second"]), ("same", "ambiguous"))
                    self.assertEqual(int(row["gap_ms"]), gap)
                    self.assertEqual(int(row["second_received"]), size + int(gap > 0))


class Accounting(unittest.TestCase):
    def test_three_clean_cycles(self):
        for distinct in (False, True):
            for changes in (False, True):
                ledger = Outstanding(clean=True, distinct=distinct)
                good = 0
                for i, n in enumerate(SIZES * 3):
                    frame = response(n, 100 + (i if changes else 0))
                    good += ledger.attempt(n, [frame]) == 0
                expected = len(set(SIZES)) if distinct and not changes else 54
                self.assertEqual(good, expected)

    def test_both_orders_clear_only_for_next_attempt(self):
        for distinct in (False, True):
            for a, b in ((1, 2), (2, 1)):
                ledger = Outstanding(clean=True, distinct=distinct)
                self.assertIsNone(ledger.attempt(13, []))
                self.assertIsNone(ledger.attempt(13, [response(13, a), response(13, b)]))
                self.assertEqual(ledger.attempt(13, [response(13, 3)]), 0)

    def test_permanent_loss_and_unknown_start(self):
        for distinct in (False, True):
            ledger = Outstanding(clean=True, distinct=distinct)
            self.assertIsNone(ledger.attempt(13, []))
            for i in range(10):
                self.assertIsNone(ledger.attempt(13, [response(13, i)]))
                self.assertEqual(ledger.attempt(57, [response(57, i)]), 0)
            lost = Outstanding(clean=False, distinct=distinct)
            self.assertIsNone(lost.attempt(13, [response(13, 11)]))

    def test_duplicate_or_reexecution_can_exhaust_old_count(self):
        a, b = response(13, 30), response(13, 31)
        for distinct in (False, True):
            for exact in (False, True):
                ledger = Outstanding(clean=True, distinct=distinct)
                self.assertIsNone(ledger.attempt(13, []))
                copy = a if exact else response(13, 35)
                # Both observations come from A. B is still outstanding.
                self.assertIsNone(ledger.attempt(13, [a, b"\x00" + copy]))
                picked = ledger.attempt(13, [b])  # third send, delayed B
                self.assertEqual(picked, None if distinct and exact else 0)

    def test_corruption_and_surplus_invalidate_clean_start(self):
        for frames in ([b"\0"], [response(13, 1), response(13, 2)]):
            ledger = Outstanding(clean=True)
            self.assertIsNone(ledger.attempt(13, frames))
            self.assertIsNone(ledger.attempt(13, [response(13, 3)]))

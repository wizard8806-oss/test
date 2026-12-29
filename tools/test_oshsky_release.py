"""Checks on the exported synthetic trials. No JAR, TCP or equipment required."""
from collections import Counter
import csv
from itertools import product
from pathlib import Path
import unittest


def recorded(kind):
    path = (Path(__file__).resolve().parents[1] / "docs" / "reports"
            / f"oshsky-release-{kind}-20261229.csv")
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


class Release(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trials = recorded("loopback")

    def test_matrix_and_measured_times(self):
        cases = list(product(("stream", "channel"),
                             ("single", "normal", "drain", "live", "finish",
                              "split", "unread", "nonzero", "plain"), [37], [0], [3000]))
        cases += list(product(["channel"], ["unread", "live"], [37], [1], [3000]))
        cases += list(product(["channel"], ["unread", "drain"], (7, 13, 57), [0], [3000]))
        cases += list(product(["channel"], ["unread", "drain", "live"], [37], [0], [10000]))
        fields = ("trial", "reader", "condition", "payload_bytes", "policy", "period_ms")
        self.assertCountEqual([tuple(r[k] for k in fields) for r in self.trials],
                              [tuple(map(str, (n, *case))) for case in cases for n in (1, 2)])
        for row in self.trials:
            self.assertTrue(0 <= int(row["first_try_ms"]) - int(row["period_ms"]) < 50)

    def test_busy_verdict_independently_seen_by_gateway(self):
        for row in self.trials:
            results = [row[k] for k in ("first", "second", "after_extra")]
            self.assertEqual(results.count("busy"), int(row["logged_refusals"]))
            self.assertEqual(results.count("fresh") + 1, int(row["forwarded_total"]))
            self.assertEqual(row["established_endpoints"], "2" if row["condition"] == "live" else "0")
        self.assertEqual(Counter((r["first"], r["after_extra"]) for r in self.trials),
                         {("fresh", "-"): 38, ("busy", "fresh"): 14, ("busy", "busy"): 6})

    def test_matched_closes_and_controls(self):
        for row in self.trials:
            kind = row["condition"]
            queued = kind in {"unread", "nonzero", "plain"}
            self.assertEqual(row["unread_before_close_checks"],
                             row["payload_bytes"] if queued or kind == "finish" else "0")
            self.assertEqual(row["tcp_resets"], "1" if queued else "0")
            if row["policy"] == "1":
                self.assertEqual(row["first"], "fresh")
            elif kind == "live":
                self.assertEqual([row["first"], row["second"], row["extra"], row["after_extra"]],
                                 ["busy", "busy", "received", "busy"])
            elif queued and row["reader"] == "channel":
                self.assertEqual([row["first"], row["second"], row["extra"], row["after_extra"]],
                                 ["busy", "busy", "injected", "fresh"])
            else:
                self.assertEqual(row["first"], "fresh")

    def test_controlled_input_and_output_failures(self):
        cases = recorded("memory")
        self.assertEqual(len(cases), 7)
        self.assertEqual({(r["condition"], r["policy"], r["first_byte"]):
                          (r["closed_on_read"], r["first"], r["second"], r["third"],
                           int(r["output_failures"])) for r in cases}, {
            ("eof", "0", "0"): ("true", "fresh", "-", "-", 0),
            ("error", "0", "0"): ("false", "busy", "fresh", "-", 1),
            ("error", "0", "89"): ("false", "busy", "fresh", "-", 1),
            ("live", "0", "0"): ("false", "busy", "busy", "fresh", 1),
            ("delivered", "0", "0"): ("false", "busy", "busy", "fresh", 1),
            ("error", "1", "0"): ("false", "fresh", "-", "-", 0),
            ("live", "1", "0"): ("false", "fresh", "-", "-", 0),
        })

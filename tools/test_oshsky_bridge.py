"""In-memory safety checks and cross-checks of the isolated Gateway fixture."""
import csv
from pathlib import Path
import unittest

from oshsky_gateway_lab.bridge import exchange
from oshsky_gateway_lab.bridge_trials import Pair, matrix, run
from oshsky_gateway_lab.drain_trials import framed, request, response


REQUEST = request(13)
FRAME = response(13, 3000)
NORMAL = [(0, "client", REQUEST), (40, "peer", FRAME)]


class Guard(unittest.TestCase):
    def test_splits_and_cancel(self):
        self.assertEqual(matrix(), (1972, 5423, 493, 126))

    def test_reject_before_forwarding(self):
        for data in (b"", REQUEST[:6], REQUEST + REQUEST, request(9),
                     REQUEST[:-1] + bytes([REQUEST[-1] ^ 1]),
                     framed(bytes.fromhex("011000840001020000"))):
            pair, _ = run([(0, "client", data)])
            self.assertFalse(pair.requests or pair.delivered)
        pair, _ = run([(0, "peer", FRAME), *NORMAL])
        self.assertFalse(pair.requests or pair.delivered)

    def test_deadlines_and_invalid_payload(self):
        query = NORMAL[:1]
        for data in (b"", b"\x00", b"\x00\x00" + FRAME, FRAME + FRAME, FRAME + b"\x00",
                     framed(bytes([1, 0x83, 2])), response(9, 1), FRAME[:-2] + b"\x00\x00"):
            pair, _ = run(query + [(10, "peer", data)])
            self.assertFalse(pair.delivered)
        for rest in ([(4600, "peer", FRAME)], [(5000, "peer", FRAME)],
                     [(1, "peer", FRAME[:1]), (500, "peer", FRAME[1:2]),
                      (503, "peer", FRAME[2:])], [(100, "client", REQUEST)]):
            pair, _ = run(query + rest)
            self.assertEqual((pair.requests, pair.delivered), ([REQUEST], []))

    def test_abort_even_while_holding_and_on_extra_data(self):
        for side, data in (("client", b""), ("client", REQUEST), ("peer", FRAME), ("peer", b"")):
            for at in (40, 100, 540, 541):
                pair, _ = run(NORMAL + [(at, side, data)])
                self.assertFalse(pair.delivered)
        for end in ([(542, b"x"), (543, b"")], [(542, OSError())],
                    [(542, bytes(513))], [(1041, b"")]):
            pair, result = run(NORMAL, end=end)
            self.assertFalse(pair.delivered)
            self.assertEqual(result.status, "unconfirmed end")

    def test_eof_then_different_size_and_complete_history_required(self):
        def retry(delay, history, size, end=None):
            _, first = run([(0, "client", REQUEST), (1, "client", b"")],
                           end=end, history=history)
            t = first.recovery.closed.closed_ms + delay
            events = [(t, "client", request(size)), (t+250, "peer", response(size, 3200))]
            return run(events, size, start=t, previous=first)[0]

        self.assertFalse(retry(2999, (), 27).requests)
        self.assertFalse(retry(3000, (), 27, [(501, b"")]).requests)
        self.assertFalse(retry(3000, (), 13).delivered)
        self.assertFalse(retry(3000, None, 27).delivered)
        self.assertFalse(retry(3000, (27,), 27).delivered)
        self.assertEqual(retry(3000, (), 27).delivered, [response(27, 3200)])

    def test_traffic_during_quiet_window_and_double_retry(self):
        _, first = run(NORMAL)
        for t in (4000, 8000):
            pair, _ = run([(t, "client", REQUEST), (t+100, "peer", FRAME)],
                          start=t, previous=first)
            self.assertFalse(pair.requests or pair.delivered)

    def test_failed_caller_and_upstream_io(self):
        def denied(_):
            raise BrokenPipeError
        for destination, status in (("peer", "io"), ("client", "delivery failed")):
            pair = Pair(NORMAL, [(542, b"")], 0)
            if destination == "peer":
                pair.peer.sendall = denied
            else:
                pair.deliver = denied
            result = exchange(pair, 13, history=())
            self.assertEqual(result.status, status)
            self.assertTrue(pair.peer.closed)
            self.assertFalse(pair.delivered)


class RecordedBridge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / "docs/reports/oshsky-bridge-20261229.csv"
        with path.open(encoding="utf8", newline="") as stream:
            cls.rows = list(csv.DictReader(stream))

    def test_matching_controls_and_recovery(self):
        keys = {(r["fault"], int(r["expected"]), int(r["gap_ms"]),
                 r["follow"], int(r["wait_ms"])) for r in self.rows}
        self.assertEqual(len(keys), len(self.rows))
        for fault, sizes in (("abort", (7, 9, 41, 57)), ("drop", (9, 57))):
            for size in sizes:
                for wait in (3000, 10000):
                    for follow in ("direct", "fresh"):
                        self.assertIn((fault, size, 0, follow, wait), keys)
                for follow in ("before", "after", "wrong", "same"):
                    self.assertIn((fault, size, 0, follow, 3000), keys)
        for r in self.rows:
            size, fault, follow = int(r["expected"]), r["fault"], r["follow"]
            self.assertEqual(int(r["forwarded"]), int(follow not in ("none", "direct")))
            if follow != "none":
                self.assertGreaterEqual(int(r["retry_ms"]), int(r["wait_ms"]))
            if follow == "direct":
                self.assertEqual((r["first"], r["second"]), ("bare", "refused"))
            elif fault in ("abort", "drop"):
                self.assertEqual(r["first"], "cancelled")
                self.assertEqual(int(r["received"]) + int(r["discarded"]),
                                 size + (1 if fault == "drop" else -1))
                self.assertGreater(int(r["discarded"]), 0)
            if follow == "fresh":
                self.assertEqual(r["second"], "accepted")
            elif follow in ("same", "after", "before", "wrong"):
                self.assertIn(r["second"], {"same": ("ambiguous",), "after": ("second",)}
                              .get(follow, ("byte count", "excess bytes")))

    def test_payload_and_prefix_controls(self):
        status = dict(short="incomplete", normal="accepted", joined="accepted", old="ambiguous",
                      badcrc="CRC", repeat="ambiguous", corrupt="CRC", double="second",
                      trailing="trailing bytes", lone="incomplete")
        for r in self.rows:
            fault = r["fault"]
            if fault == "zero":
                self.assertEqual(r["first"], "accepted" if int(r["gap_ms"]) <= 500 else "incomplete")
            elif fault not in ("abort", "drop"):
                self.assertEqual(r["first"], status[fault])

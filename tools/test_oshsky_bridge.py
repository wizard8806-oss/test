"""In-memory safety checks and cross-checks of the isolated Gateway fixture."""
import csv
from pathlib import Path
import unittest

from oshsky_gateway_lab.association import SIZES
from oshsky_gateway_lab.bridge import LAB_SIZES, exchange
from oshsky_gateway_lab.bridge_trials import Pair, matrix, run
from oshsky_gateway_lab.drain import FirstReply
from oshsky_gateway_lab.drain_trials import framed, request, response


REQUEST = request(13)
FRAME = response(13, 3000)
NORMAL = [(0, "client", REQUEST), (40, "peer", FRAME)]


class Guard(unittest.TestCase):
    def test_short_39_byte_reply_needs_the_actual_tail(self):
        # Synthetic fragments. Model both 38 bytes in total and 38 after the zero.
        frame = response(39, 1000)
        for length in (37, 38):
            base = [(0, "client", request(39)), (200, "peer", b"\0"),
                    (260, "peer", frame[:length])]
            tail = frame[length:]
            for ms, data, state in (
                    (None, None, "incomplete"), (499, tail, "accepted"),
                    (500, tail, "accepted"), (501, tail, "incomplete"),
                    (500, tail[:-1] + bytes([tail[-1] ^ 1]), "CRC")):
                with self.subTest(length=length, at=ms, verdict=state):
                    extra = [] if ms is None else [(200 + ms, "peer", data)]
                    pair, outcome = run(base + extra, size=39)
                    self.assertEqual(outcome.status, state)
                    self.assertEqual(pair.delivered, [frame] if state == "accepted" else [])

    def test_splits_and_cancel(self):
        self.assertEqual(set(LAB_SIZES), set(SIZES) | {27})
        self.assertEqual(matrix(), (2788, 7667, 697, 182))

    def test_two_leading_zeros_at_1802(self):
        # Only lengths and inter-arrival times from 29 December. The bytes,
        # initial latency, history and clean connection close are synthetic.
        for size, gap in ((57, 359), (13, 172)):
            body = response(size, 3000)
            corrupt = body[:-1] + bytes([body[-1] ^ 1])
            for data, history, expected in (
                    (body, (), "accepted"), (body, (size,), "ambiguous"),
                    (body, None, "ambiguous"), (corrupt, (), "CRC")):
                with self.subTest(size=size, gap=gap, history=history, expected=expected):
                    events = [(0, "client", request(size)), (30, "peer", b"\x00"),
                              (30 + gap, "peer", data)]
                    pair, result = run(events, size, history=history)
                    self.assertEqual(result.status, expected)
                    self.assertEqual(pair.delivered, [body] if expected == "accepted" else [])

    def test_ambiguous_single_byte_entries_at_2055(self):
        # The two identical log entries could be one zero logged twice.
        # If a second byte really preceded a valid reply, do not skip it.
        tx = [(0, "client", request(15))]
        zero = (216, "peer", b"\x00")
        frame = response(15, 3000)
        reply = (315, "peer", frame)
        pair, _ = run(tx + [zero, reply], 15)
        self.assertEqual(pair.delivered, [frame])
        for value in range(256):
            extra = bytes([value])
            for prefix in ([zero, (216, "peer", extra)], [(216, "peer", b"\x00" + extra)]):
                pair, _ = run(tx + prefix + [reply], 15)
                self.assertEqual(pair.delivered, [])

    def test_extra_byte_at_1842(self):
        # No suffix value or CRC was recorded. Try every possible suffix on
        # an invented valid frame, including when there is no stale history.
        prefix = [(0, "client", request(7)), (277, "peer", b"\x00"), (344, "peer", response(7, 3000))]
        for history in ((), SIZES, None):
            for value in range(256):
                pair, result = run(prefix + [(602, "peer", bytes([value]))], 7, history=history)
                self.assertEqual((pair.delivered, result.status, result.received), ([], "second", 9))
        # At 257 ms a decision could already be made just before the suffix.
        for hold, status in ((257, "accepted"), (258, "second"), (500, "second")):
            gate = FirstReply(request(7), 0, hold=hold, possible_old=())
            gate.advance(277, b"\x00")
            gate.advance(344, response(7, 3000))
            gate.advance(602, b"\x7f")
            self.assertEqual(gate.state, status)

    def test_partial_batch_at_1843(self):
        # Gateway recorded lengths, not the payload. Try both a 44-byte
        # fragment and a leading zero followed by only 43 response bytes.
        body = response(45, 3000)
        for prefix in (body[:44], b"\x00" + body[:43]):
            for value in range(256):
                late = (5320, "peer", bytes([value]))
                pair, first = run([(0, "client", request(45)), (333, "peer", prefix), late], 45)
                self.assertEqual((first.status, first.received, pair.delivered), ("incomplete", 44, []))
                self.assertEqual(first.recovery.closed.closed_ms, 834)
                # Worst case only. Assume the byte reaches a different socket
                # while a new synthetic response is being held for validation.
                start = first.recovery.closed.closed_ms + 3000
                pair, second = run([(start, "client", request(27)),
                                    (start + 1200, "peer", response(27, 3200)), late],
                                   27, start=start, previous=first, history=SIZES)
                self.assertEqual((second.status, second.received, pair.delivered), ("second", 28, []))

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

    def test_delayed_from_first_forward_across_quiet_window(self):
        # One observer clock. A frame sent before the next connection is
        # dropped in this model. At the boundary the new socket sees it.
        late = 6622
        old = response(39, 1000)
        for close in range(3300, 3701):
            start = close + 3000
            for size in (27, 39):
                _, first = run([(0, "client", request(39)), (close, "client", b"")], 39)
                fresh = response(size, 3200)
                events = [(start, "client", request(size))]
                if start <= late:
                    events.append((late, "peer", old))
                events.append((start + 200 + 319, "peer", fresh))
                pair, result = run(events, size, history=SIZES, previous=first, start=start)
                if late > start + 200:
                    expected = "second" if size == 39 else "excess bytes"
                elif late >= start:
                    expected = "early traffic"
                else:
                    expected = "ambiguous" if size == 39 else "accepted"
                self.assertEqual(result.status, expected, (close, size))
                self.assertEqual(bool(pair.requests), expected != "early traffic")
                self.assertEqual(pair.delivered, [fresh] if expected == "accepted" else [])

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
    def test_gateway_bursts_at_1842(self):
        path = Path(__file__).resolve().parents[1] / "docs/reports/oshsky-bridge-bursts-20261229.csv"
        with path.open(encoding="utf8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        cases = {(r["fault"], int(r["expected"]), r["follow"]): r for r in rows}
        self.assertEqual((len(rows), len(cases)), (6, 6))
        for fault, size, gap in (("burst", 57, 73), ("burst", 7, 67), ("burstTail", 7, 67)):
            for follow, control in (("none", "accepted"), ("history", "ambiguous")):
                row = cases[fault, size, follow]
                self.assertEqual(int(row["gap_ms"]), gap)
                self.assertEqual(row["first"], "second" if fault == "burstTail" else control)
                self.assertEqual(int(row["received"]), size + 1 + (fault == "burstTail"))
                self.assertEqual((row["discarded"], row["forwarded"], row["second"]), ("0", "0", "-"))

    def test_delayed_from_initial_forward(self):
        path = Path(__file__).resolve().parents[1] / "docs/reports/oshsky-bridge-elapsed-20261229.csv"
        with path.open(encoding="utf8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        cases = {(int(r["close_target_ms"]), r["follow"], int(r["wait_ms"])): r for r in rows}
        self.assertEqual((len(rows), len(cases)), (30, 30))
        for close in (3300, 3522, 5000):
            for delay in (3000, 10000):
                for follow in ("late39", "both39", "clean39", "control27", "clean27"):
                    row = cases[close, follow, delay]
                    self.assertEqual((row["fault"], row["expected"]), ("elapsed", "39"))
                    self.assertEqual(row["first"], "timeout" if close == 5000 else "cancelled")
                    self.assertEqual((row["received"], row["discarded"]), ("0", "0"))
                    self.assertGreaterEqual(int(row["retry_ms"]), delay)
                    late, tx = int(row["old_ms"]), int(row["next_tx_ms"])
                    self.assertLess(int(row["closed_notice_ms"]), 6622)
                    if follow.startswith("clean"):
                        self.assertEqual(late, -1)
                    else:
                        self.assertIn(late, range(6622, 6650))
                    if follow.startswith("clean") or delay == 10000 or close == 5000:
                        self.assertGreater(tx, late)
                        if follow == "late39":
                            expected = ("timeout", 0)
                        else:
                            expected = ("accepted", 27) if follow.endswith("27") else ("ambiguous", 39)
                    elif close == 3522:
                        self.assertEqual(tx, -1)
                        expected = ("early traffic", 0)
                    else:
                        self.assertTrue(0 < tx < late < tx + 319)
                        expected = {"late39": ("ambiguous", 39), "both39": ("second", 78),
                                    "control27": ("excess bytes", 39)}[follow]
                    self.assertEqual(int(row["forwarded"]), int(tx > 0))
                    self.assertEqual((row["second"], int(row["second_received"])), expected)

    def test_new_sizes_and_stand_delay(self):
        path = Path(__file__).resolve().parents[1] / "docs/reports/oshsky-bridge-ram-20261229.csv"
        with path.open(encoding="utf8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        index = {(r["fault"], int(r["expected"]), r["follow"], int(r["wait_ms"])): r for r in rows}
        self.assertEqual(len(index), len(rows))
        self.assertEqual(len(index), 28)
        for length in (17, 23, 25, 39):
            for fault, expect in (("normal", "accepted"), ("repeat", "ambiguous"), ("corrupt", "CRC")):
                self.assertEqual(index[fault, length, "none", 3000]["first"], expect)
        for delay in (3000, 10000):
            plain = index["abort", 23, "direct", delay]
            drained = index["abort", 23, "fresh", delay]
            self.assertEqual((plain["second"], plain["forwarded"]), ("refused", "0"))
            self.assertEqual((drained["received"], drained["discarded"]), ("1", "21"))
            self.assertEqual((drained["second"], drained["forwarded"]), ("accepted", "1"))
        for delay, follow, expected, size in (
                (3000, "late39", "ambiguous", 39), (3000, "clean39", "ambiguous", 39),
                (3000, "late27", "excess bytes", 39), (10000, "late39", "timeout", 0),
                (10000, "late27", "timeout", 0), (10000, "control27", "accepted", 27)):
            row = index["silent", 39, follow, delay]
            self.assertEqual(row["first"], "timeout")
            self.assertGreaterEqual(int(row["first_end_ms"]), 5000)
            self.assertGreaterEqual(int(row["retry_ms"]), delay)
            self.assertEqual((row["second"], int(row["second_received"])), (expected, size))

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

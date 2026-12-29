"""Synthetic FC03 reads and a virtual clock only. No ports or station data."""
from unittest import TestCase
from unittest.mock import patch

from oshsky_gateway_lab import bridge_trials
from oshsky_gateway_lab.association import SIZES
from oshsky_gateway_lab.bridge import exchange_adaptive
from oshsky_gateway_lab.bridge_trials import Pair
from oshsky_gateway_lab.drain_trials import framed, request, response


def attempt(events, size=13, *, history=(), previous=None, end=None, start=0):
    pair = Pair(events, end or (), start)
    if end is None:
        pair.peer.read_until = lambda count, deadline: b""  # Immediate EOF after shutdown
    outcome = exchange_adaptive(pair, size, history=history, previous=previous)
    return pair, outcome


TX = (0, "client", request(13))
FRAME = response(13, 3100)
OLD = response(13, 1100)
NORMAL = [TX, (40, "peer", FRAME)]


class Adaptive(TestCase):
    def test_same_outcomes_on_original_fragment_and_cancel_matrix(self):
        with patch.object(bridge_trials, "exchange", exchange_adaptive):
            self.assertEqual(bridge_trials.matrix(), (2788, 7667, 697, 182))

    def test_fast_path_needs_a_whole_frame_and_confirmed_close(self):
        for size in SIZES:
            frame = response(size, 3100)
            tx = (0, "client", request(size))
            pair, result = attempt([tx, (40, "peer", frame)], size,
                                   history=(27,), end=[(43, b"")])
            self.assertEqual((result.status, result.received), ("accepted", size))
            self.assertEqual((pair.now(), pair.delivered), (43, [frame]))
            self.assertEqual(result.possible_old, {27, size})

    def test_slow_first_response_boundary_is_relative_to_transmission(self):
        # Time spent waiting for the request is not part of the reply budget.
        for delay, extra in ((499, 0), (500, 501)):
            events = [(80, "client", request(13)), (80 + delay, "peer", FRAME)]
            pair, result = attempt(events)
            self.assertEqual((result.status, pair.delivered), ("accepted", [FRAME]))
            self.assertEqual(pair.now(), 80 + delay + extra)

    def test_no_shortcut_on_fragmentation_or_zero_even_in_one_chunk(self):
        for size in sorted(set(SIZES)):
            frame = response(size, 3100)
            for prefix in (b"", b"\0"):
                data = prefix + frame
                for split in range(1, len(data) + 1):
                    events = [(0, "client", request(size)), (40, "peer", data[:split])]
                    if split < len(data):
                        events.append((51, "peer", data[split:]))
                    pair, result = attempt(events, size)
                    expected = 40 if not prefix and split == size else events[-1][0] + 501
                    self.assertEqual((pair.now(), result.status, pair.delivered),
                                     (expected, "accepted", [frame]), (size, prefix, split))

    def test_equal_length_or_unknown_history_cannot_identify_a_fresh_reply(self):
        for history in (None, (13,), (57, 13, 45)):
            for frame in (OLD, FRAME, b"\0" + OLD):
                pair, result = attempt([TX, (40, "peer", frame)], history=history)
                self.assertEqual((result.status, pair.now(), pair.delivered),
                                 ("ambiguous", 541, []))

    def test_group_four_rejects_delayed_group_two_with_valid_crc(self):
        history = ()
        for index, size in enumerate(SIZES[:4]):
            # The fourth group receives the second group's marker after 2 seconds.
            late = index == 3
            frame = response(size, 1001 if late else 1000 + index)
            events = [(0, "client", request(size)), (2000 if late else 40, "peer", frame)]
            pair, result = attempt(events, size, history=history)
            self.assertEqual(pair.delivered, [] if late else [frame])
            self.assertEqual(result.status, "ambiguous" if late else "accepted")
            history = result.possible_old

    def test_unreported_predecessor_is_indistinguishable(self):
        # Negative control: falsely declaring a pristine upstream admits this
        # valid frame, even when it actually came from a prior session.
        events = [TX, (40, "peer", OLD)]
        pristine, _ = attempt(events, history=())
        untrusted, _ = attempt(events, history=None)
        self.assertEqual(pristine.delivered, [OLD])
        self.assertFalse(untrusted.delivered)

    def test_945_ms_tail_is_discarded_not_reused(self):
        # Timings from the 22:10 gateway log. Body and EOF are synthetic.
        # A late frame can still arrive during the half-close. Even a valid
        # CRC at this point must never rescue this request or feed the next.
        frame = response(9, 3100)
        events = [(0, "client", request(9)), (252, "peer", b"\0")]
        for gap, reason, discarded in ((945, "eof", 9), (1214, "timeout", 0)):
            arrival = 252 + gap
            pair, result = attempt(events, 9, end=[(arrival, frame), (arrival + 1, b"")])
            self.assertEqual((result.status, result.received, pair.delivered),
                             ("incomplete", 1, []))
            self.assertEqual((result.recovery.closed.reason, result.recovery.closed.discarded),
                             (reason, discarded))
            start = result.recovery.closed.closed_ms + 3000
            retry = [(start, "client", request(9)), (start + 230, "peer", frame)]
            next_pair, _ = attempt(retry, 9, start=start, previous=result)
            self.assertFalse(next_pair.delivered)

    def test_reconnect_inherits_previous_risk_and_holds_first_clean_reply(self):
        for size, history in ((13, ()), (27, ()), (27, None)):
            _, first = attempt([TX, (2, "client", b"")], history=history)
            start = first.recovery.closed.closed_ms + 3000
            frame = response(size, 1100)
            events = [(start, "client", request(size)), (start + 250, "peer", frame)]
            pair, result = attempt(events, size, start=start, previous=first)
            self.assertEqual(pair.now(), start + 250 + 501)
            allowed = size == 27 and history is not None
            self.assertEqual(pair.delivered, [frame] if allowed else [])
            self.assertEqual(result.status, "accepted" if allowed else "ambiguous")

    def test_late_frame_in_quiet_window_or_before_reconnect_is_blocked(self):
        for delay, arrival in ((2999, 250), (3000, 50), (3000, 200)):
            _, first = attempt(NORMAL)
            start = first.recovery.closed.closed_ms + delay
            events = [(start, "client", request(27)), (start + arrival, "peer", OLD)]
            pair, _ = attempt(events, 27, start=start, previous=first)
            self.assertFalse(pair.requests or pair.delivered)

    def test_second_message_or_cancel_during_hold_vetoes_output(self):
        for history, frame in (((), b"\0" + FRAME), ((13,), OLD), (None, FRAME)):
            for side, data in (("peer", FRAME), ("peer", b"\0"),
                               ("client", b""), ("client", TX[2])):
                for delay in (0, 258, 500):
                    events = [TX, (40, "peer", frame), (40 + delay, side, data)]
                    pair, _ = attempt(events, history=history)
                    self.assertEqual((pair.requests, pair.delivered), ([TX[2]], []))

    def test_fast_path_drain_rejects_more_input_or_missing_eof(self):
        # After shutdown, unread input comes from the drain queue.
        for end in ([(41, OLD), (42, b"")], [(40, b"x"), (41, b"")],
                    [(41, OSError())], [(540, b"")], []):
            pair, result = attempt(NORMAL, end=end)
            self.assertEqual((result.status, pair.delivered), ("unconfirmed end", []))
            self.assertTrue(pair.peer.closed)

    def test_absolute_deadlines_include_final_eof_and_no_sliding_window(self):
        for eof, expected in ((4999, "accepted"), (5000, "timeout")):
            pair, result = attempt([TX, (4498, "peer", FRAME)], end=[(eof, b"")])
            self.assertEqual(result.status, expected)
            self.assertEqual(pair.delivered, [FRAME] if expected == "accepted" else [])
        for arrival, eof in ((4999, 5000), (5000, 5001)):
            pair, _ = attempt([TX, (arrival, "peer", FRAME)], end=[(eof, b"")])
            self.assertFalse(pair.delivered)
        for at in (540, 541):
            events = [TX, (40, "peer", b"\0"), (500, "peer", FRAME[:-1]),
                      (at, "peer", FRAME[-1:])]
            pair, _ = attempt(events)
            self.assertEqual(pair.delivered, [FRAME] if at == 540 else [])

    def test_invalid_reply_does_not_leak_bytes(self):
        corrupt = FRAME[:-1] + bytes([FRAME[-1] ^ 1])
        for data in (corrupt, b"\0" + corrupt, b"\0\0" + FRAME, FRAME + OLD,
                     b"", FRAME[:-1], response(9, 1100), framed(bytes([1, 0x83, 2]))):
            pair, _ = attempt([TX, (40, "peer", data)])
            self.assertEqual((pair.requests, pair.delivered), ([TX[2]], []))

    def test_writes_rejected_before_forwarding(self):
        for raw in (framed(bytes.fromhex("010600840001")),
                    framed(bytes.fromhex("011000840001020001"))):
            pair, _ = attempt([(0, "client", raw)])
            self.assertFalse(pair.requests or pair.delivered)

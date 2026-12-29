"""Zero-prefixed FC03 assembly. Synthetic bodies, independent virtual clocks."""
from unittest import TestCase

from oshsky_gateway_lab.bridge import LAB_SIZES, exchange_adaptive, exchange_after_zero
from oshsky_gateway_lab.bridge_trials import Pair
from oshsky_gateway_lab.drain_trials import framed, request, response


FRESH = response(9, 3100)
OLD = response(9, 1100)
ZERO = (252, "peer", b"\0")


class AfterZero(TestCase):
    def attempt(self, events, *, size=9, history=(), previous=None, start=0, end=None,
                route=exchange_after_zero):
        pair = Pair([(start, "client", request(size)), *events], end or (), start)
        if end is None:
            pair.peer.read_until = lambda count, deadline: b""  # Immediate clean EOF
        result = route(pair, size, history=history, previous=previous)
        self.assertTrue(pair.peer.ended and pair.peer.closed)
        self.assertEqual(pair.requests, [request(size)])
        self.assertEqual(len(pair.delivered), int(result.status == "accepted"))
        return pair, result

    def test_recorded_delays_use_the_new_window_only(self):
        for first, gap in ((252, 945), (5, 1214)):
            events = [(first, "peer", b"\0"), (first + gap, "peer", FRESH)]
            _, old = self.attempt(events, route=exchange_adaptive)
            self.assertEqual(old.status, "incomplete")
            pair, result = self.attempt(events)
            self.assertEqual((result.received, pair.delivered), (10, [FRESH]))
            self.assertEqual(pair.now(), first + gap + 501)

    def test_known_intervals_and_short_39_byte_case(self):
        # The traces describe lengths and timings only, never the bodies.
        traces = ((9, 301, 207), (57, 101, 253), (15, 216, 99),
                  (9, 5, 1214), (17, 74, 177), (9, 252, 945))
        for route, limit in ((exchange_adaptive, 500), (exchange_after_zero, 1500)):
            for size, first, gap in traces:
                body = response(size, 3100)
                for history in ((), (size,), None):
                    events = [(first, "peer", b"\0"), (first + gap, "peer", body)]
                    pair, _ = self.attempt(events, size=size, history=history, route=route)
                    self.assertEqual(pair.delivered, [body] if gap <= limit and history == () else [])
            # The remaining case lacks a byte. The schedules here are synthetic.
            frame = response(39, 3100)
            for partial in (frame[:-1], frame[1:]):
                pair, _ = self.attempt([ZERO, (310, "peer", partial)], size=39, route=route)
                self.assertFalse(pair.delivered)

    def test_night_start_2255_has_no_proof_of_the_real_suffix(self):
        # Only the two arrival times and the size are from the Gateway log.
        frame = response(15, 3100)
        for route in (exchange_adaptive, exchange_after_zero):
            def replay(payload, history=()):
                return self.attempt([(118, "peer", b"\0"), (273, "peer", payload)],
                                    size=15, history=history, route=route)

            pair, _ = replay(frame)
            self.assertEqual((pair.now(), pair.delivered), (774, [frame]))
            for history in (None, (15,)):
                for candidate in (frame, response(15, 1100)):
                    pair, result = replay(candidate, history)
                    self.assertEqual((result.status, pair.delivered), ("ambiguous", []))
            for bit in range(len(frame) * 8):
                damaged = bytearray(frame)
                damaged[bit // 8] ^= 1 << (bit % 8)
                pair, _ = replay(bytes(damaged))
                self.assertFalse(pair.delivered, bit)

    def test_night_followups_any_extra_byte_in_hold_blocks_delivery(self):
        # Observed timings and lengths, synthetic bodies and trailing bytes.
        for size, first, gap in ((45, 267, 80), (7, 351, 205), (9, 64, 259), (7, 101, 159)):
            frame = response(size, 3100)
            arrival = first + gap
            events = [(first, "peer", b"\0"), (arrival, "peer", frame)]
            for route in (exchange_adaptive, exchange_after_zero):
                pair, _ = self.attempt(events, size=size, route=route)
                self.assertEqual((pair.now(), pair.delivered), (arrival + 501, [frame]))
                for extra in (b"\0", b"\xff"):
                    for offset in (0, 1, 499, 500):
                        pair, _ = self.attempt([*events, (arrival + offset, "peer", extra)],
                                               size=size, route=route)
                        self.assertFalse(pair.delivered, (size, gap, extra, offset))

    def test_2256_tail_after_the_hold_cannot_be_detected_by_a_longer_assembly(self):
        # One connection with a clean EOF. Remaining events belong to the
        # upstream simulator, not proof that another client receives the byte.
        for route in (exchange_adaptive, exchange_after_zero):
            for size, first, full, offsets in ((7, 351, 556, (261, 4925)), (9, 64, 323, (6290,))):
                body = response(size, 3100)
                events = [(first, "peer", b"\0"), (full, "peer", body)]
                events += [(full + offset, "peer", b"\xff") for offset in offsets]
                pair, result = self.attempt(events, size=size, route=route)
                if size == 7:
                    self.assertEqual((pair.delivered, result.status, pair.now()), ([], "second", 817))
                else:
                    self.assertEqual((pair.delivered, pair.now()), ([body], 824))
                    pair_unknown, _ = self.attempt(events, size=size, route=route, history=None)
                    self.assertFalse(pair_unknown.delivered)
                self.assertEqual([t for t, _, _ in pair.events], [full + offsets[-1]])
                self.assertGreater(pair.events[0][0], 5000)

    def test_group_five_history_reaches_group_fourteen(self):
        from oshsky_gateway_lab.pump2_cycle import SIZES

        self.assertEqual((SIZES[4], SIZES[13]), (9, 9))
        _, failed = self.attempt([ZERO])
        history = failed.possible_old
        # Even successful intervening reads of other lengths cannot rule
        # out a queued reply to the fifth read.
        for size in SIZES[5:13]:
            _, result = self.attempt([(40, "peer", response(size, 2000))],
                                     size=size, history=history)
            history = result.possible_old
            self.assertIn(9, history)
        for frame in (FRESH, OLD):
            pair, _ = self.attempt([ZERO, (1466, "peer", frame)], history=history)
            self.assertFalse(pair.delivered)
        # Deliberately false provenance admits even the old marker.
        pair, _ = self.attempt([ZERO, (1466, "peer", OLD)], history=())
        self.assertEqual(pair.delivered, [OLD])

    def test_every_split_including_partial_header_and_split_crc(self):
        for size in LAB_SIZES:
            frame = response(size, 1000)
            raw = b"\0" + frame
            for split in range(1, len(raw)):
                for gap in (1499, 1500, 1501):
                    events = [(40, "peer", raw[:split]), (40 + gap, "peer", raw[split:])]
                    pair, result = self.attempt(events, size=size)
                    self.assertEqual(pair.delivered, [frame] if gap <= 1500 else [],
                                     (size, split, gap, result.status))

    def test_many_chunks_do_not_slide_or_restart_the_limit(self):
        frame = response(57, 3010)
        parts = [ZERO] + [(252 + 26 * i, "peer", bytes([b]))
                          for i, b in enumerate(frame[:-1], 1)]
        for gap in (1500, 1501):
            pair, _ = self.attempt([*parts, (252 + gap, "peer", frame[-1:])], size=57)
            self.assertEqual(pair.delivered, [frame] if gap == 1500 else [])

    def test_fast_whole_and_nonprefixed_fragments_retain_old_limits(self):
        for size in LAB_SIZES:
            frame = response(size, 0)  # Embedded zeros are data.
            for at, delay in ((20, 0), (499, 0), (500, 501)):
                pair, _ = self.attempt([(at, "peer", frame)], size=size, history=(99,))
                self.assertEqual((pair.now(), pair.delivered), (at + delay, [frame]))
            for gap in (500, 501, 945):
                pair, _ = self.attempt([(30, "peer", frame[:3]), (31, "peer", frame[3:4]),
                                        (30 + gap, "peer", frame[4:])], size=size)
                self.assertEqual(pair.delivered, [frame] if gap == 500 else [])

    def test_same_length_predecessor_or_unknown_history_blocks_either_marker(self):
        for history in (None, (13, 9, 57)):
            for frame in (OLD, FRESH):
                pair, result = self.attempt([ZERO, (1466, "peer", frame)], history=history)
                self.assertEqual((result.status, pair.delivered), ("ambiguous", []))

    def test_retry_after_three_seconds_preserves_history(self):
        for size, frame, status in ((9, OLD, "ambiguous"), (9, FRESH, "ambiguous"),
                                    (27, response(27, 3100), "accepted")):
            _, first = self.attempt([ZERO])
            self.assertEqual(first.status, "incomplete")
            start = first.recovery.closed.closed_ms + 3000
            pair, result = self.attempt([(start + 230, "peer", b"\0"),
                                         (start + 1730, "peer", frame)],
                                        size=size, previous=first, start=start)
            self.assertEqual(result.status, status)
            self.assertEqual(pair.delivered, [frame] if size == 27 else [])
            self.assertEqual(result.possible_old, {9, size})

    def test_late_input_without_zero_during_a_new_read(self):
        # Only the sizes and intervals are from the two concurrent pauses.
        # The frames and their arrival on a new connection are hypothetical.
        for route in (exchange_adaptive, exchange_after_zero):
            for size, arrival in ((57, 12916), (13, 13151)):
                for pause, reason in ((3000, "timeout"), (4000, "ambiguous")):
                    _, first = self.attempt([], size=size, route=route)
                    self.assertEqual((first.status, first.recovery.closed.closed_ms),
                                     ("timeout", 5000))
                    start = first.recovery.closed.closed_ms + pause
                    events = [(arrival, "peer", response(size, 1100))]
                    pair, retry = self.attempt(events, size=size, start=start,
                                               previous=first, route=route)
                    self.assertEqual((retry.received, retry.status, pair.delivered),
                                     (size, reason, []))

    def test_hold_starts_only_after_assembly_and_vetoes_duplicates(self):
        for frame in (OLD, FRESH):
            for at in (0, 1, 499, 500):
                pair, _ = self.attempt([ZERO, (1752, "peer", frame), (1752 + at, "peer", OLD)])
                self.assertFalse(pair.delivered)
        pair, result = self.attempt([ZERO, (1752, "peer", FRESH)],
                                    end=[(2254, OLD), (2255, b"")])
        self.assertEqual((result.status, result.recovery.closed.discarded, pair.delivered),
                         ("unconfirmed end", 9, []))

    def test_cancel_or_overlap_during_extended_read_and_held_reply(self):
        for client in (b"", request(9)):
            for at in (1100, 1752, 1900, 2252):
                events = [ZERO, (at, "client", client)]
                if at > 1752:
                    events.insert(1, (1752, "peer", FRESH))
                pair, result = self.attempt(events, end=[(at + 1, OLD), (at + 2, b"")])
                self.assertEqual(result.status, "overlap" if client else "cancelled")
                self.assertEqual((pair.delivered, result.recovery.closed.discarded), ([], 9))

    def test_late_suffix_is_discarded_at_shutdown_and_never_reused(self):
        pair, failed = self.attempt([ZERO], end=[(1754, OLD), (1755, b"")])
        self.assertEqual((failed.status, failed.recovery.closed.discarded, pair.delivered),
                         ("incomplete", 9, []))
        start = failed.recovery.closed.closed_ms + 3000
        _, retry = self.attempt([(start + 250, "peer", OLD)], start=start, previous=failed)
        self.assertEqual(retry.status, "ambiguous")

    def test_global_limit_includes_hold_and_final_eof(self):
        for first, eof, status in ((2998, 4999, "accepted"), (2998, 5000, "timeout"),
                                   (2999, 5000, "timeout"), (3001, 5001, "timeout")):
            _, outcome = self.attempt([(first, "peer", b"\0"), (first + 1500, "peer", FRESH)],
                                      end=[(eof, b"")])
            self.assertEqual(outcome.status, status)
        pair, _ = self.attempt([ZERO, (1752, "peer", FRESH)], end=[])
        self.assertFalse(pair.delivered)

    def test_invalid_payloads_never_release_a_partial_or_repaired_frame(self):
        corrupt = FRESH[:-1] + bytes([FRESH[-1] ^ 1])
        for data in (b"\0" + FRESH, corrupt, FRESH[:-1], response(13, 3100),
                     framed(b"\x01\x83\x02"), FRESH + OLD, FRESH + b"\0", b""):
            pair, _ = self.attempt([ZERO, (1466, "peer", data)])
            self.assertFalse(pair.delivered)

    def test_writes_never_reach_the_source(self):
        for body in (bytes.fromhex("010600840001"), bytes.fromhex("011000840001020001")):
            raw = framed(body)
            for split in range(1, len(raw)):
                pair = Pair([(0, "client", raw[:split]), (10, "client", raw[split:])], (), 0)
                exchange_after_zero(pair, 9, history=())
                self.assertFalse(pair.requests or pair.delivered)

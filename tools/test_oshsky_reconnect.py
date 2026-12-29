"""Synthetic replies, profile B lengths. No connection or live data."""
import unittest
from itertools import product

from oshsky_gateway_lab.combined import sample, windows
from oshsky_gateway_lab.reconnect import (
    FRESH, OLD, RULES, decide, measured, score, virtual,
)
from test_oshsky_zero_stream import framed


EXPECTED = {
    # Fresh, old despite fresh, old alone, withheld, missed fresh (overlap).
    (0, 0): (25, 11, 7, 2, 11),
    (200, 0): (28, 8, 5, 4, 8),
    (0, 500): (16, 1, 7, 21, 20),
    (200, 500): (20, 1, 5, 19, 16),
}


class Reconnect(unittest.TestCase):
    old = sample(1, 1000)
    new = sample(1, 3000)

    def test_matrix(self):
        for wait, hold in RULES:
            result = score(virtual(wait), hold)
            self.assertEqual(result, EXPECTED[wait, hold])
            self.assertEqual(sum(result[:4]), 45)
            self.assertEqual(result.fresh + result.missed_fresh, 36)
            reverse = score(virtual(wait), hold, fresh_first=True)
            self.assertEqual(reverse, result if wait or hold else (26, 10, 7, 2, 10))

    def test_gateway_deliveries(self):
        for wait, hold in RULES:
            rows = list(measured(wait))
            self.assertCountEqual([(t.old_target_ms, t.new_delay_ms) for t in rows],
                                  list(product(OLD, FRESH)))
            for t in rows:
                self.assertTrue(3000 <= t.connected_ms < 3025)
                self.assertTrue(wait <= t.sent_ms - t.connected_ms < wait + 20)
                if t.old_target_ms < 3000:
                    self.assertEqual(t.old_rx_ms, -1)
                else:
                    self.assertTrue(0 <= t.old_rx_ms - t.old_target_ms < 40)
                if t.new_delay_ms == -1:
                    self.assertEqual(t.new_rx_ms, -1)
                else:
                    self.assertTrue(0 <= t.new_rx_ms - t.sent_ms - t.new_delay_ms < 40)
            self.assertEqual(score(rows, hold), EXPECTED[wait, hold])

    def test_real_delays_with_artificial_duplicates(self):
        delays = [w.next_reply_ms for w in windows()]
        self.assertEqual(len(delays), 11)
        for wait, hold in RULES:
            actual = score(virtual(wait, delays), hold)
            self.assertEqual(sum(actual[:4]), 99)
            self.assertEqual(actual.stale_with_fresh,
                             1 if hold else (23 if wait else 34))

    def test_pre_request_discard_and_split_at_boundary(self):
        for split in range(1, len(self.old)):
            self.assertIsNone(decide(3200, 500, [(3150, self.old[:split]),
                                                  (3250, self.old[split:])]))
        self.assertEqual(decide(3200, 500, [(3150, self.old), (3350, self.new)]), self.new)
        self.assertEqual(decide(3200, 500, [(3200, self.old)]), self.old)

    def test_second_chunk_including_boundary(self):
        for second in (self.old, self.new, self.new[:1], b'\0'):
            self.assertIsNone(decide(3000, 500, [(3100, self.old), (3600, second)]))
            self.assertEqual(decide(3000, 500, [(3100, self.old), (3601, second)]), self.old)
        self.assertIsNone(decide(3000, 0, [(3100, self.old + self.new)]))

    def test_whole_frame_required_before_hold_starts(self):
        for split in range(1, len(self.new)):
            parts = [(3050, b'\0'), (3100, self.new[:split]), (3500, self.new[split:])]
            self.assertEqual(decide(3000, 500, parts), self.new)
            self.assertIsNone(decide(3000, 500, parts + [(3999, self.old)]))

    def test_controls(self):
        corrupt = self.new[:-1] + bytes([self.new[-1] ^ 1])
        for invalid in (sample(2, 3000), corrupt, framed(bytes((1, 0x83, 2))), b'\0', b''):
            self.assertIsNone(decide(3000, 0, [(3100, invalid)]))
        self.assertIsNone(decide(3000, 500, []))
        self.assertIsNone(decide(3000, 0, [(8000, self.new)]))
        self.assertIsNone(decide(3000, 500, [(7500, self.new)]))
        self.assertEqual(decide(3000, 500, [(7499, self.new)]), self.new)

    def test_next_group_and_same_group(self):
        # Thirteen old bytes are invalid for the 57-byte second group.
        parts = [(3650, self.old), (3900, sample(2, 3000))]
        self.assertIsNone(decide(3500, 0, parts, pos=2))
        # Even a successful 39-byte counter read cannot protect a later
        # 13-byte request against a matching duplicate arriving after it.
        counter = sample(13, 1201)
        self.assertEqual(decide(3000, 0, [(3320, counter)], pos=13), counter)
        self.assertEqual(decide(3321, 500, [(3650, self.old)]), self.old)

    def test_delayed_under_later_query_of_same_size(self):
        # Positions 2 and 4 both return 57 bytes. The address is absent
        # from the FC03 response even though the queries differ.
        older = sample(2, 1000)
        for wait, hold in RULES:
            sent = 4100 + wait
            self.assertEqual(decide(sent, hold, [(sent + 150, older)], pos=4), older)
            self.assertIsNone(decide(sent, hold, [(sent + 150, older)], pos=3))

    def test_identical_observations(self):
        for wait, hold in RULES:
            # Either the previous answer is delayed or the current one
            # succeeds. Both have the same value, wire bytes and arrival time.
            trials = list(virtual(wait, (-1, 319), (3000 + wait + 319, -1)))
            observed = [[(at, sample(1, 1234)) for at in (t.old_rx_ms, t.new_rx_ms)
                         if at != -1] for t in trials]
            self.assertEqual(observed[0], observed[3])
            for t, parts in zip(trials, observed):
                if len(parts) == 1:
                    self.assertEqual(decide(t.sent_ms, hold, parts), sample(1, 1234))
                else:
                    self.assertIsNone(decide(t.sent_ms, 500, parts))


if __name__ == "__main__":
    unittest.main()

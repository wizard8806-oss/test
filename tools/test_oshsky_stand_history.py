"""Offline switches, silent channels and late replies on the Stand fixture."""
from itertools import product
import unittest

from oshsky_gateway_lab.stand_history import History
from oshsky_gateway_lab.zero_stream import Rejected
from test_oshsky_stand_pressure import BIN, CLOCK, packet, read


def initial():
    return History(packet(0), convention=BIN, trust=CLOCK, now=500)


def switched():
    h = initial()
    first = h.push(packet(1, {21: 2}), now=1500)
    assert first.selected is None and first.analog[1].receipt.count == 3
    return h


def confirm(t=2, changes=None):
    # The selected second drive has no new event since t=1 (receipt tick 0).
    edits = {21: 2, 4: 3, 80: 0, 15: 314}
    edits.update(changes or {})
    return packet(t, edits)


class DriveHistory(unittest.TestCase):
    def test_hold_one_publication_then_release_once(self):
        h = switched()
        decision = h.push(confirm(), now=2500)
        self.assertTrue(decision.deferred)
        self.assertEqual(decision.selected.upper_ms, 2749)
        self.assertEqual(decision.selected.hundredths_bar, 314)
        self.assertIsNone(decision.analog[1])
        self.assertIsNone(h.push(confirm(3), now=3500).selected)
        self.assertEqual([a.revision for a in h.analog[1]], [1])
        self.assertEqual(h.analog[1][0].receipt.upper_ms, 1749)
        with self.assertRaises(Rejected):
            read(packet(1, {21: 2}), confirm(), now=2500)

    def test_newest_supersedes_pending_and_repeated_value_is_valid(self):
        h = switched()
        for t in (2, 3):
            update = h.push(packet(t, {21: 2}), now=t*1000+500)
            self.assertFalse(update.deferred)
            self.assertEqual(update.selected.count, t+2)
            self.assertEqual(update.selected.hundredths_bar, 314)
        self.assertEqual(len(h.analog[1]), 3)

    def test_never_promote_unselected_or_reuse_on_return(self):
        h = initial()
        self.assertIsNotNone(h.push(packet(1), now=1500).selected)
        self.assertIsNone(h.push(confirm(), now=2500).selected)
        self.assertIsNone(h.push(confirm(3), now=3500).selected)
        # The other channel received a sample while unselected at t=3.
        for t in (4, 5):
            self.assertIsNone(h.push(packet(t, {3: 2, 78: 2, 15: 260}),
                                     now=t*1000+500).selected)
        self.assertEqual([a.revision for a in h.analog[0]], [1, 2, 3])

    def test_rapid_alternation(self):
        h = initial()
        for t in range(1, 15):
            result = h.push(packet(t, {21: 1+t%2}), now=t*1000+500)
            self.assertIsNone(result.selected)
        self.assertEqual(list(map(len, h.analog)), [14, 14])
        self.assertEqual(list(map(len, h.main)), [14]*4)

    def test_lost_link_quality_panel_counter_raw_or_tick(self):
        for index, value in ((36, 1024), (16, 0), (15, 260), (4, 2),
                             (79, 358), (80, 1), (21, 0), (21, 1)):
            with self.subTest(index=index):
                h = switched()
                result = h.push(confirm(changes={index: value}), now=2500)
                self.assertIsNone(result.selected)
                self.assertIsNone(h.push(confirm(3), now=3500).selected)
        self.assertIsNone(switched().push(confirm(3), now=3500).selected)

    def test_gap_before_switch_or_quality_recovery_is_not_a_changeover(self):
        h = initial()
        h.push(packet(2, {21: 2}), now=2500)
        after = packet(3, {21: 2, 4: 4, 80: 1, 15: 314})
        self.assertIsNone(h.push(after, now=3500).selected)
        h = initial()
        h.push(packet(1, {21: 2, 16: 0}), now=1500)
        h.push(packet(2, {21: 2}), now=2500)
        self.assertIsNone(h.push(after, now=3500).selected)

    def test_expiry_and_elapsed_time(self):
        # The publication limit (3 s) is independent of receipt age (5 s).
        with self.assertRaises(Rejected):
            switched().push(confirm(), now=4750)
        for now in (3750, 3751):
            h = initial()
            h.push(packet(1, {21: 2, 80: 65535}), now=1500)
            result = h.push(confirm(changes={80: 65535}), now=now)
            if now == 3750:
                self.assertEqual(result.selected.upper_ms, 4999)
            else:
                self.assertIsNone(result.selected)
        # A two-second RTC step over one publication must not reduce the age.
        jump = packet(2, {21: 2, 4: 3, 80: 0, 15: 314}, offset=1)
        self.assertEqual(switched().push(jump, now=3500).selected.upper_ms, 3749)
        self.assertIsNone(switched().push(jump, now=4751).selected)

    def test_bad_frame_replay_or_restart_cancels_confirmation(self):
        for bad in (packet(0), packet(1, {21: 2}), confirm()[:-1],
                    confirm(changes={83: 2}), confirm(changes={60: 32})):
            h = switched()
            with self.assertRaises(Rejected):
                h.push(bad, now=2300)
            self.assertIsNone(h.push(confirm(), now=2500).selected)
        for bad, now in ((packet(2, epoch=2), 2500), (confirm(), 1499)):
            h = switched()
            with self.assertRaises(Rejected):
                h.push(bad, now=now)
            with self.assertRaises(Rejected):
                h.push(confirm(), now=2500)

    def test_independent_link_failure_and_zero_frequency(self):
        h = initial()
        r = h.push(packet(1, {36: 1 << 10}), now=1500)
        self.assertIsNotNone(r.selected)
        self.assertIsNone(r.analog[1])
        self.assertIsNone(r.main[1])
        self.assertEqual(r.main[0].hz_tenths, 0)
        self.assertEqual(r.main[3].fault, 9)
        all_down = h.push(packet(2, {36: 15 << 9}), now=2500)
        self.assertEqual(all_down.main, (None,)*4)
        self.assertEqual(all_down.analog, (None,)*2)
        self.assertIsNone(all_down.selected)
        restored = h.push(packet(3), now=3500)
        self.assertEqual(restored.main[1].hz_tenths, 370)
        self.assertIsNone(restored.selected)
        self.assertIsNotNone(h.push(packet(4), now=4500).selected)

    def test_counter_rollback_then_repeat_is_not_a_new_event(self):
        h = switched()
        h.push(packet(2, {21: 2, 4: 2, 74: 1}), now=2500)
        after = h.push(packet(3, {21: 2, 4: 3, 74: 2}), now=3500)
        self.assertIsNone(after.selected)
        self.assertIsNone(after.main[1])
        self.assertIsNotNone(after.main[0])
        self.assertIsNotNone(after.analog[0])

    def test_exhaustive_selection_and_read_schedule(self):
        # Initial reference and four one-second steps through midnight.
        # The independent oracle knows which simulated reads completed.
        for choices in product((1, 2), repeat=4):
            for arrivals in product(range(4), repeat=4):
                h = initial()
                selected, prior, counts, ticks = 1, False, [65535, 2], [65535]*2
                delivered = set()
                for t, (ch, mask) in enumerate(zip(choices, arrivals), 1):
                    for i in range(2):
                        if mask & (1 << i):
                            counts[i] = (counts[i]+1) % 65536
                            ticks[i] = t-1
                    edits = {3: counts[0], 4: counts[1], 78: ticks[0], 80: ticks[1],
                             21: ch, 15: 260 if selected == 1 else 314}
                    update = h.push(packet(t, edits), now=t*1000+500)
                    arrived = bool(mask & (1 << (ch-1)))
                    expected = selected == ch and (arrived or prior)
                    self.assertEqual(update.selected is not None, expected)
                    if expected:
                        value = update.selected
                        key = (ch, counts[ch-1])
                        self.assertEqual((value.channel, value.count), key)
                        self.assertNotIn(key, delivered)
                        self.assertEqual(value.upper_ms, 1749 if arrived else 2749)
                        delivered.add(key)
                    prior = arrived and selected != ch
                    selected = ch

    def test_delayed_reply_with_new_count_is_indistinguishable(self):
        # Two physical histories: a constant 357 or a change to 400 with
        # the previous 357 delivered again by the simulated drive.
        results = []
        for sensor, delayed in ((357, False), (400, True)):
            delivered = 357 if delayed else sensor
            h = initial()
            h.push(packet(1, {21: 2, 79: delivered}), now=1500)
            results.append(h.push(confirm(), now=2500).selected)
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[1].hundredths_bar, 314)


if __name__ == "__main__":
    unittest.main()

"""Synthetic pressure comparisons. No I/O and no field thresholds."""
from itertools import product
import unittest

from oshsky_gateway_lab.stand_pair import PairMonitor
from oshsky_gateway_lab.zero_stream import Rejected
from test_oshsky_stand_pressure import BIN, CLOCK, packet


def monitor(band=10):
    return PairMonitor(packet(0), convention=BIN, trust=CLOCK, now=500,
                       band=band, spacing_ms=3500)


class Agreement(unittest.TestCase):
    def test_never_uses_previous_panel_readout_or_setpoint(self):
        lab = monitor()
        result = lab.push(packet(1, {15: 0, 21: 2}), now=1500)
        self.assertEqual((result.first, result.second), (260, 314))
        self.assertEqual(result.oldest_upper_ms, 1749)
        self.assertEqual(result.direction, -1)
        self.assertFalse(result.repeated)
        self.assertTrue(lab.push(packet(2), now=2500).repeated)

    def test_each_receipt_must_advance_in_the_same_publication(self):
        for edits in ({3: 65535, 78: 65535}, {4: 2, 80: 65535}, {4: 4},
                      {3: 32767}, {4: 1}, {78: 65535}, {80: 65535},
                      {80: 1}, {16: 0}, {21: 0}, {21: 3}, {36: 1 << 9},
                      {36: 1 << 10}, {77: 199}, {79: 1001}):
            with self.subTest(edits=edits):
                self.assertIsNone(monitor().push(packet(1, edits), now=1500))
        self.assertIsNone(monitor().push(packet(2), now=2500))

    def test_threshold_is_inclusive_and_symmetric(self):
        for sign, raw in product((-1, 1), (0, 1, 4, 5, 6, 30)):
            test = monitor().push(packet(1, {79: 330-sign*raw}), now=1500)
            self.assertEqual(test.direction, sign if raw > 5 else 0)
        self.assertIsNotNone(monitor().push(packet(1, {77: 200, 79: 1000}), now=1500))

    def test_reverse_difference_or_recovery_breaks_trend(self):
        lab = monitor()
        lab.push(packet(1), now=1500)
        self.assertFalse(lab.push(packet(2, {77: 400}), now=2500).repeated)
        self.assertEqual(lab.push(packet(3, {79: 330}), now=3500).direction, 0)
        self.assertFalse(lab.push(packet(4), now=4500).repeated)

    def test_no_reuse_during_silence(self):
        for gap in (3, 4):
            lab = monitor()
            lab.push(packet(1), now=1500)
            frozen = {3: 0, 4: 3, 78: 0, 80: 0}
            for n in range(2, gap+1):
                self.assertIsNone(lab.push(packet(n, frozen), now=n*1000+500))
            renewed = packet(gap+1, {3: 1, 4: 4})
            self.assertEqual(lab.push(renewed, now=gap*1000+1500).repeated, gap == 3)

    def test_failure_or_partial_update_interrupts_successive_pairs(self):
        for edits in ({36: 1024}, {36: 512}, {16: 0}, {21: 0}, {79: 0},
                      {4: 3, 80: 0}):
            lab = monitor()
            lab.push(packet(1), now=1500)
            self.assertIsNone(lab.push(packet(2, edits), now=2500))
            recovered = lab.push(packet(3, {4: edits.get(4, 4)+1}), now=3500)
            self.assertFalse(recovered.repeated)

    def test_crc_replay_and_clock_rejection_interrupt_trend(self):
        for bad in (packet(1), packet(2)[:-1], packet(2, {83: 2}),
                    packet(2, offset=8), packet(2, {60: 777})):
            lab = monitor()
            lab.push(packet(1), now=1500)
            with self.assertRaises(Rejected):
                lab.push(bad, now=2400)
            self.assertFalse(lab.push(packet(2), now=2500).repeated)
        for changed in (packet(1, epoch=2), packet(1, {5: 0})):
            with self.assertRaises(Rejected):
                monitor().push(changed, now=1500)
        with self.assertRaises(Rejected):
            monitor().push(packet(1), now=3750)

    def test_all_two_step_combinations(self):
        # Each new pair can have positive, zero or negative difference.
        # At each step an independent mask can stop either or both inputs.
        for masks in product(range(4), repeat=2):
            for signs in product((-1, 0, 1), repeat=2):
                counts, ticks, raw = [65535, 2], [65535, 65535], [330, 357]
                lab = monitor()
                for t, (mask, sign) in enumerate(zip(masks, signs), 1):
                    for i in (0, 1):
                        if mask & (1 << i):
                            counts[i] = (counts[i]+1) & 65535
                            ticks[i] = t-1
                            raw[i] = 330 if i == 0 else 330-10*sign
                    frame = packet(t, {3: counts[0], 4: counts[1], 77: raw[0],
                                       78: ticks[0], 79: raw[1], 80: ticks[1]})
                    got = lab.push(frame, now=t*1000+500)
                    self.assertEqual(got is not None, mask == 3)
                    if got is not None:
                        self.assertEqual(got.direction, sign)
                        self.assertEqual(got.repeated, t == 2 and masks[0] == 3
                                         and sign != 0 and signs[0] == sign)


if __name__ == "__main__":
    unittest.main()

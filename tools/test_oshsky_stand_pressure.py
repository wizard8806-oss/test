"""Synthetic pressure receipts, independent of any project or controller."""
import unittest

from oshsky_gateway_lab.drain_trials import framed
from oshsky_gateway_lab.stand_block import wire
from oshsky_gateway_lab.stand_pressure import HEADER, WORDS, Receipt, receive
from oshsky_gateway_lab.zero_stream import Rejected
from test_oshsky_stand_block import BIN, CLOCK, words


def packet(t, edits=None, **kw):
    w = words(t, **kw)
    w[77:77] = [330, w[13], 357, w[13]]
    for i, value in (edits or {}).items():
        w[i] = value
    return framed(HEADER + WORDS.pack(*w))


def read(a, b, now=1500, trust=CLOCK):
    return receive(b, a, convention=BIN, trust=trust, now=now)


class Receipts(unittest.TestCase):
    def test_wrap_midnight_and_constant_pressure(self):
        self.assertEqual(read(packet(0), packet(1)), Receipt(1, 0, 330, 260, 1749, 278))

    def test_other_channel(self):
        old, new = packet(0, {21: 2}), packet(1, {21: 2})
        self.assertEqual(read(old, new), Receipt(2, 3, 357, 314, 1749, 278))
        with self.assertRaises(Rejected):
            read(packet(0), new)
        with self.assertRaises(Rejected):
            read(old, packet(1, {21: 2, 4: 2}))

    def test_clock_and_epoch(self):
        for now in (3750, 9000, 120000):
            with self.assertRaises(Rejected):
                read(packet(0), packet(1), now)
        for new in (packet(1, epoch=2), packet(1, offset=5)):
            with self.assertRaises(Rejected):
                read(packet(0), new)
        with self.assertRaises(Rejected):
            read(packet(0), packet(1), trust=None)

    def test_receipt_age(self):
        current = packet(3, {78: 65535})
        self.assertEqual(read(packet(0), current, 3750).upper_ms, 4999)
        with self.assertRaises(Rejected):
            read(packet(0), current, 3751)

    def test_no_current_sample(self):
        for edits in ({3: 65535}, {3: 65534}, {3: 32767}, {16: 0}, {21: 0}, {21: 3},
                      {77: 199}, {77: 1001}, {78: 1}, {78: 65534}, {60: 1}, {83: 2}):
            with self.subTest(edits=edits), self.assertRaises(Rejected):
                read(packet(0), packet(1, edits))

    def test_integrity_and_layout(self):
        full = packet(1)
        for bad in (full[1:], full[:-1], full+b"x", b"x"+full, wire(words(1)),
                    full[:16]+bytes([full[16] ^ 1])+full[17:], None):
            with self.assertRaises(Rejected):
                read(packet(0), bad)
            with self.assertRaises(Rejected):
                read(bad, full)

    def test_repeat(self):
        with self.assertRaises(Rejected):
            read(packet(1), packet(1))


if __name__ == "__main__":
    unittest.main()

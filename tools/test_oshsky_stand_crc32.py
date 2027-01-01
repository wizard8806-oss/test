"""Offline comparison model for a source CRC32 on the 78-word Stand block.

Assume the publisher computes a checksum over one coherent image *before*
the read. The RTU layer then frames whatever bytes it actually read. No
device I/O or assumptions about native PLC support for this operation.
"""
from struct import pack
import unittest
from functools import partial

from oshsky_gateway_lab import stand_joint, stand_crc
from oshsky_gateway_lab.drain_trials import framed
from oshsky_gateway_lab.zero_stream import Rejected, valid_crc
from test_oshsky_stand_joint import BIN, CLOCK, words


publish = partial(stand_crc.publish, profile=stand_crc.Profile.CRC32)
reply = stand_crc.reply
checked = partial(stand_crc.checked, profile=stand_crc.Profile.CRC32)


def read(current, previous, *, now=1500, trust=CLOCK):
    return stand_crc.receive(current, previous, profile=stand_crc.Profile.CRC32,
                             convention=BIN, trust=trust, now=now)


class StandCRC32(unittest.TestCase):
    def test_layout_and_reference_result(self):
        old, new = words(0), words(1)
        payload = publish(new)
        frame = reply(payload)
        self.assertEqual((len(payload), len(frame)), (160, 165))
        self.assertEqual(frame[:9], bytes.fromhex("01 03 a0 00 01 00 00 00 01"))
        self.assertEqual(frame[-6:], bytes.fromhex("79 b3 b3 b0 fc 2b"))
        self.assertEqual(checked(frame), stand_joint.wire(new))
        result = read(frame, reply(publish(old)))
        self.assertEqual(result, stand_joint.receive(stand_joint.wire(new), stand_joint.wire(old),
                                                    convention=BIN, trust=CLOCK, now=1500))
        self.assertEqual(result.hz_tenths, (0, 373, 5990, 0))
        self.assertEqual([p.hundredths_bar for p in result.pressure], [0, 260, 314, 1600])

    def test_all_changed_interior_spans(self):
        # Match the 72-word sentinel experiment in test_oshsky_stand_guard.
        # These are changes *after* source publication, before RTU framing.
        original = publish(words(1))
        other = pack(">78H", *(v ^ 0x100 for v in words(1)))
        count = 0
        for left in range(3, 75):
            for right in range(left+1, 76):
                lo, hi = 2*left, 2*right
                mixed = original[:lo] + other[lo:hi] + original[hi:]
                self.assertNotEqual(mixed, original)
                self.assertEqual(mixed[:6], mixed[150:156])
                with self.assertRaisesRegex(Rejected, "source CRC32"):
                    checked(reply(mixed))
                count += 1
        self.assertEqual(count, 2628)

    def test_changed_bytes_and_individual_bits_with_fresh_transport_crc(self):
        payload = publish(words(1))
        self.assertEqual(len(payload), 160)
        for index in range(160):
            for mask in (255, 1, 2, 4, 8, 16, 32, 64, 128):
                changed = bytearray(payload)
                changed[index] ^= mask
                with self.assertRaisesRegex(Rejected, "source CRC32"):
                    checked(reply(bytes(changed)))

    def test_transport_and_truncations(self):
        frame = reply(publish(words(1)))
        for cut in range(165):
            with self.assertRaisesRegex(Rejected, "transport"):
                checked(frame[:cut])
        for bit in range(165*8):
            damaged = bytearray(frame)
            damaged[bit//8] ^= 1 << (bit % 8)
            with self.assertRaisesRegex(Rejected, "transport"):
                checked(bytes(damaged))
        for bad in (None, bytearray(frame), b"\0"+frame, frame+b"\0", frame*2,
                    framed(b"\2"+frame[1:-2]), framed(b"\1\4"+frame[2:-2]),
                    framed(b"\1\3\x9c"+frame[3:-2]), stand_joint.wire(words(1))):
            with self.assertRaisesRegex(Rejected, "transport"):
                checked(bad)

    def test_full_replay_reference_and_expiry(self):
        first, second, third = (reply(publish(words(t))) for t in range(3))
        for frame in (first, second, third):
            self.assertTrue(valid_crc(frame))
            checked(frame)
        for current, previous in ((first, second), (second, second), (second, third)):
            with self.assertRaises(Rejected):
                read(current, previous)
        for now in (3750, 12000, 13000):
            with self.assertRaises(Rejected):
                read(second, first, now=now)
        # A previously unseen older reply still within the age budget and
        # ahead of the reference is indistinguishable from a prompt reply.
        self.assertEqual(read(second, first, now=3749).age_ms[1], 2999)
        altered = bytearray(publish(words(0)))
        altered[24] ^= 1
        with self.assertRaisesRegex(Rejected, "source CRC32"):
            read(second, reply(bytes(altered)))

    def test_counter_rollovers(self):
        for start in (65535, 0xffffffff):
            old = words(0, revision=start)
            new = words(1, revision=(start+1) & 0xffffffff)
            old[11:23:3] = old[71:75] = [65535]*4
            new[11:23:3] = [0]*4
            new[71:75] = [1]*4  # native main-row counters skip zero
            a, b = reply(publish(old)), reply(publish(new))
            got = read(b, a)
            self.assertEqual([p.count for p in got.pressure], [0]*4)
            self.assertEqual(got.states, (3, 1, 2, 65535))
            self.assertEqual(got.hz_tenths, (0, 373, 5990, 0))
            with self.assertRaises(Rejected):
                read(a, b)

    def test_semantic_checks_and_limits(self):
        prior = reply(publish(words(0)))
        for index in (3, 10, 23, 24, 52, 58, 75, 76, 77):
            row = words(1)
            row[index] ^= 1
            with self.assertRaises(Rejected):
                read(reply(publish(row)), prior)
        for row in (words(1, epoch=2), words(1, revision=2), words(1, shift=2)):
            with self.assertRaises(Rejected):
                read(reply(publish(row)), prior)
        with self.assertRaises(Rejected):
            read(reply(publish(words(1))), prior, trust=None)
        row = words(1)
        row[11], row[72], row[46] = 10, 1, 0
        got = read(reply(publish(row)), prior)
        self.assertEqual([p is None for p in got.pressure], [True, False, False, False])
        self.assertEqual(got.states, (3, None, 2, 65535))
        self.assertEqual(got.hz_tenths, (0, None, None, 0))
        # Plausible but mixed pressure. A checksum computed *after* mixing
        # has no information about the original sample.
        row = words(1)
        row[12] = 335
        mixed = publish(row)
        with self.assertRaisesRegex(Rejected, "source CRC32"):
            read(reply(mixed[:156]+publish(words(1))[156:]), prior)
        self.assertEqual(read(reply(mixed), prior).pressure[0].raw, 335)


if __name__ == "__main__":
    unittest.main()

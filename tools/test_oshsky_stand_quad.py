"""In-memory examples for the four pressure receipt fields. No I/O."""
import csv
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
import unittest

from oshsky_gateway_lab.drain_trials import framed
from oshsky_gateway_lab.stand_quad import Block, Receipt, decode, receive, wire
from oshsky_gateway_lab.stand_rtc import Format
from oshsky_gateway_lab.station_rtc import Trust, millis
from oshsky_gateway_lab.zero_stream import Rejected


START = datetime(2026, 12, 31, 23, 59, 59)
BIN, BCD = Format("binary", 7), Format("bcd", 1)
CLOCK = Trust(1, 180, millis(START, 180), 0, 250, 0, 120000)


def words(t, *, rev=None, epoch=1, fmt=BIN, shift=0):
    stamp = START + timedelta(seconds=t+shift)
    date = [stamp.second, stamp.minute, stamp.hour, stamp.day, stamp.month,
            stamp.year-2000, (stamp.isoweekday()-fmt.zero_iso) % 7]
    if fmt == BCD:
        date = [int(str(v), 16) for v in date]
    revision = t if rev is None else rev
    low = revision & 65535
    edges = [low, revision >> 16, epoch]
    return (edges + [0xfff4] + date + [10+t, 200, low, 20+t, 330, low,
                                       30+t, 357, low, 40+t, 1000, low] + edges)


def packet(t, edits=None, **kwargs):
    row = words(t, **kwargs)
    for index, value in (edits or {}).items():
        row[index] = value
    return wire(row)


def read(new, old=packet(0), *, now=1500, clock=CLOCK, fmt=BIN):
    return receive(new, old, convention=fmt, trust=clock, now=now)


class Quad(unittest.TestCase):
    def test_layout_endianness_and_all_splits(self):
        data = packet(0, rev=0x12345678)
        self.assertEqual(len(data), 57)
        self.assertEqual(data[:11], bytes.fromhex("01 03 34 56 78 12 34 00 01 ff f4"))
        self.assertEqual(data[25:31], bytes.fromhex("00 0a 00 c8 56 78"))
        block = decode(data, convention=BIN)
        self.assertEqual((block.revision, block.epoch), (0x12345678, 1))
        self.assertEqual(block.pressure_counts, (10, 20, 30, 40))
        self.assertEqual(block.samples[-1], (40, 1000, 0x5678))
        for k in range(1, len(data)):
            self.assertEqual(decode(data[:k], data[k:], convention=BIN), block)
        self.assertEqual(decode(*(bytes([v]) for v in data), convention=BIN), block)

    def test_reject_invalid_words_and_inconsistent_boundaries(self):
        for row in (words(1)[:-1], words(0)+[0], None, [True]*26, [65536]*26, [-1]*26):
            with self.assertRaises(Rejected):
                wire(row)
        with self.assertRaises(Rejected):
            Block(words(1), BIN)
        for index in (0, 1, 2, 23, 24, 25):
            with self.assertRaises(Rejected):
                read(packet(1, {index: 17}))

    def test_no_frame_resynchronization_or_invalid_crc(self):
        data = packet(1)
        for parts in ((), (None,), (data, b""), (data[:-1],), (data, data), (b"\0", data),
                      (data, b"\0"), (data[:22], b"\0", data[22:])):
            with self.assertRaises(Rejected):
                decode(*parts, convention=BIN)
        for index in range(3):
            body = bytearray(data[:-2])
            body[index] ^= 1
            with self.assertRaises(Rejected):
                read(framed(bytes(body)))
        for bit in range(len(data)*8):
            changed = bytearray(data)
            changed[bit//8] ^= 1 << (bit % 8)
            with self.assertRaises(Rejected):
                read(bytes(changed))

    def test_all_drives_and_both_calendar_conventions(self):
        for fmt in (BIN, BCD):
            old, new = packet(0, fmt=fmt), packet(1, fmt=fmt)
            self.assertEqual(decode(old, convention=fmt).stamp, START)
            got = read(new, old, fmt=fmt)
            self.assertEqual(got, (Receipt(1, 11, 200, 1, 0, 1749),
                                   Receipt(2, 21, 330, 1, 260, 1749),
                                   Receipt(3, 31, 357, 1, 314, 1749),
                                   Receipt(4, 41, 1000, 1, 1600, 1749)))

    def test_calendar_and_status(self):
        for status in range(16):
            if status != 4:
                with self.assertRaises(Rejected):
                    read(packet(1, {3: status}))
        for edits in ({4: 60}, {5: 60}, {6: 24}, {7: 0}, {8: 13}, {9: 100},
                      {10: 7}, {10: 0}):
            with self.assertRaises(Rejected):
                read(packet(1, edits))
        with self.assertRaises(Rejected):
            read(packet(1), fmt=None)

    def test_untrusted_reference_and_aged_publication(self):
        for trust in (None, replace(CLOCK, boot=True), replace(CLOCK, boot=2),
                      replace(CLOCK, lifetime_ms=1500), replace(CLOCK, mono_ms=1501)):
            with self.assertRaises(Rejected):
                read(packet(1), clock=trust)
        for old in (None, packet(0)[:-1], packet(0, epoch=2), packet(1), packet(2)):
            with self.assertRaises(Rejected):
                read(packet(1), old)
        for now in (749, 3750, 15000):
            with self.assertRaises(Rejected):
                read(packet(1), now=now)
        self.assertTrue(all(read(packet(1), now=3749)))

    def test_discontinuity_and_publication_rollover(self):
        for kwargs in (dict(rev=0), dict(rev=32768), dict(rev=0xffffffff),
                       dict(shift=-1), dict(shift=2), dict(epoch=2)):
            with self.assertRaises(Rejected):
                read(packet(1, **kwargs))
        for first in (65535, 0xffffffff):
            old = packet(0, {11: 65535}, rev=first)
            new = packet(1, {11: 0, 13: 65535}, rev=(first+1) & 0xffffffff)
            self.assertEqual(read(new, old)[0], Receipt(1, 0, 200, 65535, 0, 2749))

    def test_reject_only_the_affected_channel(self):
        expected = read(packet(1))
        for i, base in enumerate((11, 14, 17, 20)):
            count = (i+1)*10
            for index, value in ((base, count), (base, count-1), (base, count+32768),
                                 (base+1, 199), (base+1, 1001), (base+1, 65535),
                                 (base+2, 65535), (base+2, 2)):
                sample = read(packet(1, {index: value}))
                self.assertEqual(sample, expected[:i]+(None,)+expected[i+1:])
        self.assertEqual(read(packet(1, {11: 10, 14: 20, 17: 30, 20: 40})), (None,)*4)

    def test_elapsed_age_and_multiple_completions(self):
        # Channel 1 received after the old publication, before the next edge.
        new = packet(2, {13: 0, 14: 23, 16: 1, 19: 2})
        self.assertEqual(read(new, now=3750)[0].upper_ms, 4999)
        got = read(new, now=3751)
        self.assertIsNone(got[0])
        self.assertEqual(got[1].count, 23)
        self.assertEqual([v.upper_ms for v in got[1:]], [4000, 3000, 3000])

    def test_recorded_softfbs(self):
        # 39 independent screen captures of a SIM-only run. Dates for the
        # simulated receiver are assigned here, not a field clock calibration.
        path = Path(__file__).resolve().parents[1]/"docs/reports/oshsky-stand-quad-20270101.csv"
        with path.open(newline="") as handle:
            reader = csv.reader(handle)
            self.assertEqual(len(next(reader)), 26)
            rows = [tuple(map(int, row)) for row in reader]
        start = datetime(2027, 1, 1, 17, 27, 20)
        clock = Trust(1, 0, millis(start, 0), 0, 250, 0, 120000)
        previous = None
        missing = set(range(1, 41))
        repeated = quiet = 0
        updates = [0]*4
        for row in rows:
            data = wire(row)
            block = decode(data, convention=BIN)
            n = block.revision
            self.assertEqual(block.stamp, start+timedelta(seconds=n))
            self.assertEqual(block.epoch, 1)
            missing.discard(n)
            expected = []
            for i, value in enumerate((330, 340, 357, 369)):
                count = max(0, min(5, n-5*i))
                expected.append((count, value, 5*i+count) if count else (0, 0, 0))
            self.assertEqual(block.samples, tuple(expected))
            if previous is not None:
                old = decode(previous, convention=BIN)
                now = 1000*n+500
                if data == previous:
                    with self.assertRaises(Rejected):
                        read(data, previous, clock=clock, now=now)
                    repeated += 1
                    continue
                got = read(data, previous, clock=clock, now=now)
                for i, item in enumerate(got):
                    self.assertEqual(item is not None, old.samples[i] != expected[i])
                    if item is not None:
                        self.assertEqual((item.count, item.raw, item.tick), expected[i])
                        updates[i] += 1
                if n > 20:
                    self.assertEqual(got, (None,)*4)
                    quiet += 1
            previous = data
        self.assertEqual((len(rows), repeated, missing), (39, 3, {2, 10, 16, 32}))
        self.assertEqual(updates, [3, 5, 5, 4])
        self.assertEqual(quiet, 19)

    def test_boundary_and_crc_are_not_proof_of_atomicity(self):
        # An intermediate sample satisfies every bound even when its raw
        # word came from the previous scan. Only an atomic source can rule
        # this out. The receiver cannot distinguish an unchanged pressure.
        old = packet(0, {12: 330})
        new = packet(1, {12: 340})
        mixed = bytearray(new[:-2])
        mixed[27:29] = old[27:29]
        self.assertEqual(read(framed(bytes(mixed)), old)[0].raw, 330)
        self.assertEqual(read(new, old)[0].raw, 340)

    def test_counter_is_not_a_conversion_sequence(self):
        # The unobservable conversion may be new, or the drive may be
        # returning an earlier value with a fresh successful completion.
        normal = packet(1)
        cached = packet(1, {15: words(0)[15]})
        self.assertEqual(normal, cached)
        self.assertEqual(read(normal), read(cached))


if __name__ == "__main__":
    unittest.main()

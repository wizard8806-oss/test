"""Synthetic 78-word Stand replies. In-memory tests and an offline SoftFBs capture."""
import csv
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

from oshsky_gateway_lab.drain_trials import framed
from oshsky_gateway_lab.stand_joint import SOURCES, Block, decode, receive, wire
from oshsky_gateway_lab.stand_quad import Receipt
from oshsky_gateway_lab.stand_rtc import Format
from oshsky_gateway_lab.station_rtc import Trust, millis
from oshsky_gateway_lab.zero_stream import Rejected


START = datetime(2026, 12, 31, 23, 59, 59)
BIN, BCD = Format("binary", 7), Format("bcd", 1)
CLOCK = Trust(1, 180, millis(START, 180), 0, 250, 0, 120000)


def words(t, *, revision=None, epoch=1, fmt=BIN, shift=0):
    stamp = START + timedelta(seconds=t+shift)
    date = [stamp.second, stamp.minute, stamp.hour, stamp.day, stamp.month,
            stamp.year-2000, (stamp.isoweekday()-fmt.zero_iso) % 7]
    if fmt == BCD:
        date = [int(str(x), 16) for x in date]
    rev = t if revision is None else revision
    low, tick = rev & 65535, (65535+t) & 65535
    row = [0]*78
    row[:3] = row[75:] = [low, rev >> 16, epoch]
    row[3:11] = [0xfff4] + date
    row[11:23] = [10+t, 200, low, 20+t, 330, low, 30+t, 357, low, 40+t, 1000, low]
    row[23:25] = [tick, 27110]
    row[25:34] = [0, 0, 287, 1, 0, 0, 6, 0, 2]
    row[34:42] = [0, 373, 5990, 0, 0, 9, 10, 0]
    row[42:48] = [(tick-1) & 65535, 27401, 1, 2, 2, 1]
    row[48:53] = [4, 0x3f80, 0, 0, 32]
    row[53:57] = [3, 1, 2, 0xffff]
    row[57:63] = [27428, tick, 0, 0, 5, 9]
    row[63:75] = [1]*4 + [tick]*4 + [1+t]*4
    return row


def packet(t, edits=None, **kwargs):
    row = words(t, **kwargs)
    for index, value in (edits or {}).items():
        row[index] = value
    return wire(row)


def read(data, previous=packet(0), *, now=1500, trust=CLOCK, fmt=BIN):
    return receive(data, previous, convention=fmt, trust=trust, now=now)


class Joint(unittest.TestCase):
    def test_layout_rollover_calendar_and_values(self):
        for fmt in (BIN, BCD):
            old, new = packet(0, fmt=fmt), packet(1, fmt=fmt)
            block = decode(new, convention=fmt)
            self.assertEqual(block.words, tuple(words(1, fmt=fmt)))
            self.assertEqual((block.stamp, block.revision, block.epoch), (datetime(2027, 1, 1), 1, 1))
            self.assertEqual(block.samples[2], (31, 357, 1))
            self.assertEqual(len(block.registers), 52)
            self.assertNotIn(2801, block.registers)
            self.assertEqual([block.registers[k] for k in (2302, 2308, 2508, 3611)], [287, 2, 65535, 0])
            got = read(new, old, fmt=fmt)
            self.assertEqual(got.pressure, (Receipt(1, 11, 200, 1, 0, 1749),
                                            Receipt(2, 21, 330, 1, 260, 1749),
                                            Receipt(3, 31, 357, 1, 314, 1749),
                                            Receipt(4, 41, 1000, 1, 1600, 1749)))
            self.assertEqual((got.age_ms, got.run_mask, got.alarms), ((0, 750), 6, 0x800004))
            self.assertEqual(got.hz_tenths, (0, 373, 5990, 0))
            self.assertEqual(got.faults, (0, 0, 5, 9))
            self.assertEqual(got.states, (3, 1, 2, 65535))

    def test_width_fragmentation_and_crc(self):
        data = packet(1, revision=0x12345678)
        self.assertEqual((len(data), data[:9]), (161, bytes.fromhex("01 03 9c 56 78 12 34 00 01")))
        block = decode(data, convention=BIN)
        self.assertEqual(block.revision, 0x12345678)
        for k in range(1, len(data)):
            self.assertEqual(decode(data[:k], data[k:], convention=BIN), block)
            with self.assertRaises(Rejected):
                decode(data[:k], convention=BIN)
        for bit in range(len(data)*8):
            bad = bytearray(data)
            bad[bit//8] ^= 1 << (bit % 8)
            with self.assertRaises(Rejected):
                decode(bad, convention=BIN)
        for bad in (None, b"", b"\0"+data, data+b"\0", data*2, framed(b"\1\x83\2"),
                    framed(b"\2"+data[1:-2]), framed(b"\1\4"+data[2:-2]),
                    framed(b"\1\3\x9a"+data[3:-2])):
            with self.assertRaises(Rejected):
                decode(bad, convention=BIN)
        for bad in ([True]*78, [-1]*78, [65536]*78, [0]*77, [0]*79):
            with self.assertRaises(Rejected):
                wire(bad)
        with self.assertRaises(Rejected):
            Block(words(1), BIN)

    def test_boundaries_markers_calendar_reference(self):
        for index in (0, 1, 2, 3, 10, 23, 24, 52, 58, 75, 76, 77):
            with self.assertRaises(Rejected):
                read(packet(1, {index: words(1)[index] ^ 1}))
        for old in (None, packet(0)[:-1], packet(0, {24: 0}), packet(0, epoch=2), packet(1), packet(2)):
            with self.assertRaises(Rejected):
                read(packet(1), old)
        for trust in (None, replace(CLOCK, boot=2), replace(CLOCK, lifetime_ms=1500)):
            with self.assertRaises(Rejected):
                read(packet(1), trust=trust)
        for now in (749, 3750, 12000):
            with self.assertRaises(Rejected):
                read(packet(1), now=now)

    def test_triple_progress_and_wrap(self):
        for row in (packet(1, {23: 1, 58: 1}), packet(1, revision=2), packet(1, shift=-1),
                    packet(1, shift=2), packet(1, revision=65537), packet(1, revision=0xffffffff)):
            with self.assertRaises(Rejected):
                read(row)
        old = packet(0, {11: 65535, 71: 65535}, revision=0xffffffff)
        new = packet(1, {11: 0, 71: 1}, revision=0)
        self.assertEqual(read(new, old).pressure[0].count, 0)
        self.assertEqual(read(new, old).states[0], 3)
        self.assertIsNone(read(packet(1, {71: 0}, revision=0), old).states[0])

    def test_one_drive_at_a_time(self):
        expected = read(packet(1))
        for i in range(4):
            def drop(values):
                return values[:i]+(None,)+values[i+1:]
            main_lost = replace(expected, states=drop(expected.states), faults=drop(expected.faults),
                                hz_tenths=drop(expected.hz_tenths))
            for idx, value in ((71+i, 1), (71+i, 32769), (63+i, 0), (67+i, 1), (67+i, 65534)):
                self.assertEqual(read(packet(1, {idx: value})), main_lost)
            for idx, value in ((11+3*i, 10*(i+1)), (12+3*i, 199), (12+3*i, 1001), (13+3*i, 2)):
                self.assertEqual(read(packet(1, {idx: value})), replace(expected, pressure=drop(expected.pressure)))
            self.assertEqual(read(packet(1, {44+i: 0})), replace(expected, hz_tenths=drop(expected.hz_tenths)))

    def test_scan_order_quality_and_markers(self):
        expected = read(packet(1))
        for edit in ({42: 0}, {42: 65534}, {43: 0}):
            self.assertEqual(read(packet(1, edit)), replace(expected, hz_tenths=(None,)*4))
        for edit in ({44: 2}, {34: 1}, {44: 2, 34: 5991}):
            self.assertEqual(read(packet(1, edit)).hz_tenths, (None, 373, 5990, 0))
        unknown = replace(expected, states=(None,)*4, hz_tenths=(None,)*4, faults=(None,)*4)
        self.assertEqual(read(packet(1, {57: 0})), unknown)
        self.assertEqual(read(packet(1), packet(0, {57: 0})), unknown)
        self.assertEqual(read(packet(1, {31: 16})), replace(expected, run_mask=None))
        self.assertEqual(read(packet(1, {27: 500, 28: 0, 33: 0})), expected)

    def test_age_cutoff_and_independent_rows(self):
        # Pressure 1 and main 2 arrived just after the old publication.
        new = packet(2, {13: 0, 68: 65535})
        just = read(new, now=3750)
        self.assertEqual((just.pressure[0].upper_ms, just.states[1]), (4999, 1))
        late = read(new, now=3751)
        self.assertIsNone(late.pressure[0])
        self.assertEqual(late.pressure[1].hundredths_bar, 260)
        self.assertEqual(late.states, (3, None, 2, 65535))
        self.assertEqual(late.hz_tenths, (0, None, 5990, 0))
        self.assertEqual(late.faults, (0, None, 5, 9))

    def test_crc_does_not_prove_a_coherent_source(self):
        # A stale word between two fresh boundaries looks plausible if
        # the sender calculated the CRC after composing that mixed image.
        before = packet(0, {12: 335})
        self.assertEqual(read(packet(1, {12: 335}), before).pressure[0].raw, 335)
        with self.assertRaises(Rejected):
            read(packet(1, {75: 0}), before)

    def test_replay_softfbs(self):
        path = Path(__file__).resolve().parents[1] / "docs/reports/oshsky-stand-joint-20270101.csv"
        with path.open(newline="", encoding="utf-8") as stream:
            reader = csv.reader(stream)
            self.assertEqual(next(reader)[23:75], [f"R{i}" for i in SOURCES])
            rows = [tuple(map(int, row)) for row in reader]
        self.assertEqual(len(rows), 48)
        first = decode(wire(rows[0]), convention=BIN)
        # Synthetic calibration and transport, not a timestamp from the office.
        clock = replace(CLOCK, effective_ms=millis(first.stamp, 180))
        ref = first
        rejected, accepted = [], {}
        for index, row in enumerate(rows):
            frame = wire(row)
            block = decode(frame, convention=BIN)
            self.assertEqual(block.words, row)
            n = block.revision
            self.assertEqual((row[23], row[42], row[58]), (n, n-1, n))
            self.assertEqual(row[53:57], (0, 1, 2, 3))

            def expected(start):
                return min(3, max(0, n-start+1))

            self.assertEqual(row[11:23:3], tuple(expected(k) for k in (4, 10, 16, 22)))
            self.assertEqual(row[71:75], (expected(1), expected(7), expected(13)+expected(25), expected(19)))
            self.assertEqual(row[61], 7 if 13 <= n < 25 else 0)
            if index == 0:
                continue
            now = millis(block.stamp, 180) - clock.effective_ms + 500
            if block == ref or block.stamp == ref.stamp:
                with self.assertRaises(Rejected):
                    read(frame, wire(ref.words), trust=clock, now=now)
                rejected.append(n)
                continue
            v = read(frame, wire(ref.words), trust=clock, now=now)
            self.assertEqual(v.alarms, row[48] | (row[49] & 255) << 16)
            self.assertEqual(v.run_mask, 0)
            for i in range(4):
                main = row[71+i] > ref.words[71+i]
                ai = row[11+i*3] > ref.words[11+i*3]
                self.assertEqual(v.states[i], i if main else None)
                self.assertEqual(v.hz_tenths[i], (0, 124, 293, 376)[i] if main else None)
                self.assertEqual(v.faults[i], row[59+i] if main else None)
                self.assertEqual(v.pressure[i] is not None, ai)
                if ai:
                    self.assertEqual(v.pressure[i].hundredths_bar, (260, 280, 314, 338)[i])
            accepted[n] = v
            ref = block
        self.assertEqual((len(accepted), len(rejected), rejected[0]), (34, 13, 3))
        self.assertEqual((accepted[13].faults[2], accepted[24].faults[2], accepted[25].faults[2]),
                         (7, None, 0))
        self.assertEqual(rows[-1][11:23], (3, 330, 6, 3, 340, 12, 3, 357, 18, 3, 369, 24))
        self.assertEqual(rows[-1][34:38], (0, 124, 293, 376))
        self.assertEqual(sum(n > 27 for n in accepted), 11)


if __name__ == "__main__":
    unittest.main()

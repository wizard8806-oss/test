"""Synthetic Stand publications and negative controls. No I/O."""
from dataclasses import replace
from datetime import datetime, timedelta
import unittest

from oshsky_gateway_lab.drain_trials import framed
from oshsky_gateway_lab.stand_block import SIZE, admit, decode, wire
from oshsky_gateway_lab.stand_rtc import Format
from oshsky_gateway_lab.station_rtc import Trust, millis
from oshsky_gateway_lab.zero_stream import Rejected


BIN, BCD = Format("binary", 7), Format("bcd", 1)
START = datetime(2026, 12, 31, 23, 59, 59)
CLOCK = Trust(1, 180, millis(START, 180), 0, 250, 0, 120000)


def words(t, *, revision=None, epoch=1, convention=BIN, offset=0):
    # Independent expected offsets, including the spaces between state words.
    d = START + timedelta(seconds=t+offset)
    date = (d.second, d.minute, d.hour, d.day, d.month, d.year-2000,
            (d.isoweekday()-convention.zero_iso) % 7)
    if convention.encoding == "bcd":
        date = tuple(int(str(v), 16) for v in date)
    rev = t if revision is None else revision
    tick = (65535+t) & 65535
    w = [0]*80
    w[:3] = w[-3:] = [rev & 65535, rev >> 16, epoch]
    w[3:6] = [tick, t+2, 0xfff4]
    w[6:13] = date
    w[13:17] = [tick, 27110, 278, 1]
    w[19], w[21] = 2, 1
    w[22:26] = [0, 370, 0, 0]
    w[30:36] = [tick, 27401, 1, 2, 1, 1]
    w[36], w[37], w[40] = 4, 0x3f80, 32
    w[41], w[49], w[50], w[58] = 3, 1, 3, 3
    w[59:65] = [27428, tick, 0, 0, 0, 9]
    w[65:69], w[69:73], w[73:77] = [1]*4, [tick]*4, [t+1]*4
    return w


def block(t, *, convention=BIN, **kw):
    return decode(wire(words(t, convention=convention, **kw)), convention=convention)


def check(row, now=1400):
    return admit(decode(wire(row), convention=BIN), block(0), trust=CLOCK, now=now)


class StandBlock(unittest.TestCase):
    def test_layout_and_calendar_conventions(self):
        for fmt in (BIN, BCD):
            old, new = block(0, convention=fmt), block(1, convention=fmt)
            self.assertEqual(old.stamp, START)
            self.assertEqual(new.stamp, datetime(2027, 1, 1))
            self.assertEqual(new.pressure_counts, (0, 3))
            r = new.registers
            self.assertEqual([r[a] for a in (2800, 2808, 2816, 2824)], [3, 1, 3, 3])
            result = admit(new, old, trust=CLOCK, now=1400)
            self.assertEqual(result.age_ms, (0, 650))
            self.assertEqual((result.pressure_raw, result.pressure_channel_raw), (278, 1))
            self.assertEqual((result.run_mask, result.alarms), (2, 0x800004))
            self.assertEqual(result.hz_tenths, (0, 370, 0, 0))
            self.assertEqual(result.faults, (0, 0, 0, 9))
        raw = wire(words(1, revision=0x1234abcd))
        self.assertEqual(raw[:9], bytes.fromhex("01 03 a0 ab cd 12 34 00 01"))
        self.assertEqual(decode(raw, convention=BIN).revision, 0x1234abcd)

    def test_strict_frame_and_fragments(self):
        raw = wire(words(1))
        self.assertEqual((len(raw), SIZE), (165, 165))
        target = block(1)
        for cut in range(1, SIZE):
            self.assertEqual(decode(raw[:cut], raw[cut:], convention=BIN), target)
            with self.assertRaises(Rejected):
                decode(raw[:cut], convention=BIN)
        for bad in (b"", b"\0"+raw, raw+b"\0", raw*2, framed(b"\1\x83\2"),
                    framed(b"\2"+raw[1:-2]), framed(b"\1\4"+raw[2:-2]),
                    framed(b"\1\3\x9e"+raw[3:-2]), raw[:-1]+bytes([raw[-1]^1])):
            with self.assertRaises(Rejected):
                decode(bad, convention=BIN)
        with self.assertRaises(Rejected):
            decode(raw, b"x", convention=BIN)

    def test_calendar_map_and_boundaries(self):
        for idx, value in ((5, 0), (5, 5), (5, 6), (5, 12), (6, 60), (7, 60),
                           (8, 24), (9, 0), (10, 13), (11, 100), (12, 2),
                           (14, 0), (40, 31)):
            row = words(1)
            row[idx] = value
            with self.assertRaises(Rejected):
                decode(wire(row), convention=BIN)
        for bad in (None, True, "binary", BCD, Format("binary", 1)):
            with self.assertRaises(Rejected):
                decode(wire(words(0)), convention=bad)
        for slot in (0, 1, 2, 77, 78, 79):
            row = words(1)
            row[slot] ^= 1
            with self.assertRaises(Rejected):
                check(row)

    def test_splits_and_unobservable_torn_interior(self):
        a, b = words(0), words(1)
        for cut in range(1, 80):
            row = a[:cut]+b[cut:]
            if row == a:  # Same epoch and high word in the final two slots.
                self.assertEqual(decode(wire(row), convention=BIN), block(0))
            else:
                with self.assertRaises(Rejected):
                    decode(wire(row), convention=BIN)
        # Equal boundary words and CRC cannot prove an atomic source copy.
        a[15] = 256
        mixed = b[:15]+a[15:17]+b[17:]
        self.assertEqual(check(mixed).pressure_raw, 256)

    def test_order_epoch_and_rollover(self):
        for start in (0, 1, 65535, 0xffffffff):
            old = block(0, revision=start)
            current = block(1, revision=(start+1) & 0xffffffff)
            self.assertEqual(admit(current, old, trust=CLOCK, now=1400).run_mask, 2)
        for wrong in (block(1, revision=0), block(1, revision=2), block(1, revision=0x80000000),
                      block(1, revision=0xffffffff), block(1, epoch=2),
                      block(1, offset=-1), block(1, offset=-2), block(1, convention=BCD)):
            with self.assertRaises(Rejected):
                admit(wrong, block(0), trust=CLOCK, now=1400)
        row = words(1)
        row[13] = 65535
        with self.assertRaises(Rejected):
            check(row)

    def test_untrusted_reference_and_freshness_edges(self):
        old, new = block(0), block(1)
        for bad in (None, object(), True, replace(CLOCK, boot=True), replace(CLOCK, boot=2),
                    replace(CLOCK, zone_minutes=None), replace(CLOCK, uncertainty_ms=True),
                    replace(CLOCK, lifetime_ms=1400), replace(CLOCK, drift_ppm=-1)):
            with self.assertRaises(Rejected):
                admit(new, old, trust=bad, now=1400)
        for previous in (None, object(), new):
            with self.assertRaises(Rejected):
                admit(new, previous, trust=CLOCK, now=1400)
        self.assertEqual(check(words(1), now=3749).age_ms[1], 2999)
        for now in (749, 3750, 60000):
            with self.assertRaises(Rejected):
                check(words(1), now=now)

    def test_old_queue_can_progress(self):
        for t in range(1, 11):
            with self.assertRaises(Rejected):
                admit(block(t), block(t-1), trust=CLOCK, now=t*1000+60000)
            # Deliberately false reference. A hidden +60 s RTC jump masks the delay.
            hidden = block(t, offset=60)
            self.assertEqual(admit(hidden, block(t-1, offset=60), trust=CLOCK,
                                   now=t*1000+60000).age_ms[1], 250)
        # One missed publication can still be timely on the next attempt.
        # An age bound does not authenticate that attempt.
        self.assertEqual(check(words(1), now=2000).age_ms[1], 1250)
        self.assertEqual(admit(block(3), block(1), trust=CLOCK, now=3100).run_mask, 2)

    def test_clock_jump_against_ticks(self):
        for t, offset in ((1, 60), (120, -119)):
            with self.assertRaisesRegex(Rejected, "clock discontinuity"):
                check(words(t, offset=offset), now=(t+offset)*1000+400)
        self.assertEqual(check(words(1, offset=1), now=2400).run_mask, 2)

    def test_fresh_sequence_but_older_drive_stamp(self):
        row = words(1)
        row[70] = 65533
        result = check(row)
        self.assertEqual(result.hz_tenths, (0, None, 0, 0))
        self.assertEqual(result.faults, (0, None, 0, 9))
        row[70] = 65535
        self.assertEqual(check(row).hz_tenths[1], 370)

    def test_drive_age_limit_on_redraw(self):
        w = words(4)
        w[70] = 0  # Three ticks ago, after the previous image at tick 65535.
        self.assertEqual(check(w, now=4750).hz_tenths[1], 370)
        result = check(w, now=4751)  # 3000 + 999 + 1001 = 5000 ms
        self.assertEqual(result.hz_tenths, (0, None, 0, 0))
        self.assertEqual(result.faults, (0, None, 0, 9))

    def test_same_pressure_and_changing_counter_are_diagnostic_only(self):
        for ch, quality, seq in ((1, 1, 0), (2, 1, 1), (0, 0, 65535)):
            row = words(1)
            row[3], row[16], row[21] = seq, quality, ch
            result = check(row)
            self.assertEqual((result.pressure_raw, result.pressure_quality_raw,
                              result.pressure_channel_raw), (278, quality, ch))
            self.assertEqual(result.hz_tenths[1], 370)

    def test_independent_drive_status_and_masks(self):
        for pos, invalid in ((23, 5991), (23, 0), (33, 1), (33, 0), (66, 0),
                             (70, 65531), (74, 1)):
            row = words(1)
            row[pos] = invalid
            result = check(row)
            self.assertEqual(result.hz_tenths, (0, None, 0, 0))
            self.assertEqual(result.alarms, 0x800004)
        for pos in (30, 31, 59, 60):
            row = words(1)
            row[pos] = 123
            self.assertEqual(check(row).hz_tenths, (None,)*4)
        row = words(1)
        row[19] = 16
        self.assertIsNone(check(row).run_mask)
        for bit in range(24):
            row[36], row[37] = (1 << bit) & 65535, (1 << bit) >> 16 | 0x3f00
            self.assertEqual(check(row).alarms, 1 << bit)

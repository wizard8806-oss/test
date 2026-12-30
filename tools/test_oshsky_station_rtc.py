"""Autonomous calendar and delayed-frame trials. No PC clock or PLC access."""
from dataclasses import replace
from datetime import datetime, timedelta
from struct import Struct
import unittest

from oshsky_gateway_lab.drain_trials import framed
from oshsky_gateway_lab.station_rtc import (
    UNKNOWN_HZ, Rejected, Trust, admit, calendar, capture, decode, encode, millis,
)
from test_oshsky_station_image import compact28, sample, unpack28


START = datetime(2026, 12, 31, 23, 59, 55)
OK = (0, 0, 1, 0)
# Deliberately synthetic UTC offset, trust lifetime and error.
CLOCK = Trust(1, 180, millis(START, 180), 0, 250, 0, 120000)
WIDE = replace(CLOCK, limit_ms=15000)


def base(t, *, age=0, version=None, boot=1, update=None):
    return unpack28(compact28(sample(t, boot=boot, update=update),
                              t*2 if version is None else version, age))[0]


def event(t, *, compact=True, offset=0, **kw):
    stamp = START + timedelta(seconds=t+offset)
    return decode(encode(base(t, **kw), stamp, compact=compact), compact=compact)


class RTC(unittest.TestCase):
    def test_calendar(self):
        for year in range(100):
            for month in range(1, 13):
                d = datetime(2000+year, month, 1)
                for second in (0, 1, 58, 59):
                    stamp = d.replace(hour=23, minute=59, second=second)
                    row = base(0)
                    raw = encode(row, stamp, compact=True)
                    self.assertEqual(decode(raw, compact=True).stamp, stamp)
        self.assertEqual(calendar((59, 59, 23, 29, 2, 28)), datetime(2028, 2, 29, 23, 59, 59))
        for bad in ((60,0,0,1,1,26), (0,0,0,29,2,26), (0,0,0,0,0,0), (0,0,0,1,1,100),
                    (0,0,0,31,4,26), (0,0,24,1,1,26), (0,60,0,1,1,26)):
            with self.assertRaises(Rejected):
                calendar(bad)

    def test_capture(self):
        old, new = (59,59,23,31,12,26), (0,0,0,1,1,27)
        for split in range(1,6):
            with self.assertRaises(Rejected):
                capture(old[:split]+new[split:], new, status_before=OK, status_after=OK)
        self.assertEqual(capture(new, new, status_before=OK, status_after=OK),
                         datetime(2027, 1, 1))
        for i in range(4):
            status = list(OK)
            status[i] ^= 1
            for a,b in ((tuple(status),OK), (OK,tuple(status))):
                with self.assertRaises(Rejected):
                    capture(new, new, status_before=a, status_after=b)
        # Negative control. Re-reading the same torn but legal calendar is not proof.
        mixed = old[:3] + new[3:]
        self.assertNotIn(capture(mixed, mixed, status_before=OK, status_after=OK),
                         (calendar(old), calendar(new)))

    def test_transport_and_layout(self):
        w = base(7, update={2302: 1600, 2306: 15, 2308: 2, 2550: 65535, 2551: 65535})
        for short, size in ((True,61), (False,73)):
            frame = encode(w, START, compact=short)
            self.assertEqual(len(frame), size)
            for at in range(1,size):
                result = decode(frame[:at], frame[at:], compact=short)
                self.assertEqual((result.words, result.stamp), (w, START))
            for bad in (frame[:-1], frame + b"x", frame[:-1] + bytes([frame[-1]^1]),
                        compact28(sample(7), 14, 0), encode(w, START, compact=not short)):
                with self.assertRaises(Rejected):
                    decode(bad, compact=short)
            for k in (0, 1, 2, -2, -1):
                changed = bytearray(frame[:-2])
                changed[3+2*(k%(len(w) if short else 34))+1] ^= 1
                with self.assertRaises(Rejected):
                    decode(framed(changed), compact=short)
        frame = encode(w, START, compact=True)
        words = list(Struct(">28H").unpack(frame[3:-2]))
        words[4] &= 0x7fff
        with self.assertRaises(Rejected):
            decode(framed(frame[:3] + Struct(">28H").pack(*words)), compact=True)

    def test_frequencies(self):
        for i in range(4):
            row = list(base(10,update={2306: 15, 2550: 65535, 2551: 255}))
            shift = 7 + 2*i
            for raw in range(5991):
                row[8+i] = raw
                row[5] = (row[5] & ~(3 << shift)) | ((2 if raw else 1) << shift)
                frame = encode(row, START, compact=True)
                self.assertEqual(decode(frame, compact=True).words, tuple(row))
            for q, raw in ((0,0), (0,65535), (1,1), (2,0), (2,5991), (3,123)):
                row[8+i] = raw
                row[5] = (row[5] & ~(3 << shift)) | (q << shift)
                data = decode(encode(row, START, compact=True), compact=True)
                self.assertEqual(data.words[8+i], UNKNOWN_HZ)
                self.assertEqual((data.words[5] >> shift) & 3, 0)

    def test_midnight_and_backlog(self):
        for short in (True, False):
            last = event(0, compact=short)
            for t in range(1,11):
                row = event(t, compact=short)
                age, pressure = admit(row, last, trust=CLOCK, now=1000*t+500)
                self.assertEqual((age, pressure), ((0,750), 278))
                with self.assertRaisesRegex(Rejected, "late"):
                    admit(row, last, trust=CLOCK, now=1000*t+60000)
                last = row

    def test_exact_edges_at_display(self):
        last = event(0)
        row = event(1, age=10)
        # 1650 + 250 + 1099 = 2999. One more millisecond excludes pressure.
        self.assertEqual(admit(row,last,trust=CLOCK,now=2650)[1], 278)
        self.assertIsNone(admit(row,last,trust=CLOCK,now=2651)[1])
        self.assertIsNone(admit(event(1, age=None),last,trust=CLOCK,now=1000)[1])
        self.assertEqual(admit(row,last,trust=WIDE,now=15749)[0][1], 14999)
        with self.assertRaises(Rejected):
            admit(row,last,trust=WIDE,now=15750)
        self.assertEqual(admit(row,last,trust=CLOCK,now=750)[0], (0,0))
        with self.assertRaises(Rejected):
            admit(row,last,trust=CLOCK,now=749)

    def test_effect_of_one_second_resolution(self):
        row, old = event(1), event(0)
        for delay, expected, pressure in ((500,1000,1000), (1500,1000,1000),
                                          (2000,750,651), (2500,250,151),
                                          (2750,0,0), (12916,0,0), (13151,0,0)):
            eligible = measured = 0
            for phase in range(1000):
                now = 1000 + phase + delay
                try:
                    _, value = admit(row, old, trust=CLOCK, now=now)
                except Rejected:
                    continue
                eligible += 1
                measured += value is not None
            self.assertEqual((eligible, measured), (expected, pressure))
        for now in (13916, 14151):
            self.assertIsNone(admit(row, old, trust=WIDE, now=now)[1])

    def test_drift_expiry_and_wrong_offset(self):
        clock = replace(CLOCK, drift_ppm=20, lifetime_ms=86400000*3)
        for t in (0,1,2):
            stamp = event(86400*t)
            if t < 2:
                self.assertLess(clock.age(stamp, 86400000*t)[1], 3000)
            else:
                with self.assertRaises(Rejected):
                    clock.age(stamp, 86400000*t)
        with self.assertRaises(Rejected):
            replace(CLOCK, uncertainty_ms=3000).age(event(1), 999)

    def test_reference_and_reset(self):
        last, row = event(0), event(1)
        for clock in (None, replace(CLOCK,zone_minutes=0), replace(CLOCK,zone_minutes=240),
                      replace(CLOCK,zone_minutes=None), replace(CLOCK,boot=2),
                      replace(CLOCK,uncertainty_ms=None), replace(CLOCK,drift_ppm=None),
                      replace(CLOCK,uncertainty_ms=-1), replace(CLOCK,zone_minutes=1440),
                      replace(CLOCK,lifetime_ms=1500), replace(CLOCK,mono_ms=1600)):
            with self.assertRaises(Rejected):
                admit(row, last, trust=clock, now=1500)
        for bad in (last, event(1,boot=2), event(1,version=0x80000000),
                    event(1,offset=-1), event(1,offset=-2), event(1,offset=1)):
            with self.assertRaises(Rejected):
                admit(bad, last, trust=CLOCK, now=1500)
        with self.assertRaises(Rejected):
            admit(row, None, trust=CLOCK, now=1500)
        self.assertEqual(admit(event(1,version=0), event(0,version=0xfffffffe),
                               trust=CLOCK,now=1500)[1], 278)

    def test_drift(self):
        clock = replace(CLOCK, drift_ppm=20, lifetime_ms=14*86400000+1)
        self.assertEqual(clock.age(event(86400), 86400000)[1], 1978)
        with self.assertRaises(Rejected):
            clock.age(event(14*86400),14*86400000)

    def test_one_short_delay_is_not_a_transaction_id(self):
        # A previously unseen frame gets to the PC on a later attempt.
        # Fresh enough under this policy, yet from the earlier request.
        old = event(1)
        self.assertEqual(admit(old, event(0), trust=CLOCK, now=2000)[1], 278)
        # The same clock second is deliberately refused on the next commit.
        with self.assertRaises(Rejected):
            admit(event(2, offset=-1), old, trust=CLOCK, now=2100)
        # At display time, the same cached sample must also expire.
        with self.assertRaises(Rejected):
            CLOCK.age(old,3750)

    def test_alarm_and_channel_positions(self):
        for ch in (1, 2):
            for run in range(16):
                for bit in range(24):
                    mask = 1 << bit
                    w = base(2, update={2308: ch, 2306: run, 2550: mask & 65535,
                                        2551: 0x3f00 | (mask >> 16)})
                    frame = encode(w, START, compact=True)
                    self.assertEqual(decode(frame, compact=True).words, w)

    def test_invalid_clock_assumption(self):
        # An undetected +60 s clock error exactly cancels 60 s of latency.
        for t in range(1,11):
            delayed = event(t, offset=60)
            now = 1000*t + 60000
            # The supplied calibration here is deliberately false.
            self.assertEqual(admit(delayed,event(t-1,offset=60),trust=CLOCK,now=now)[1], 278)
            with self.assertRaises(Rejected):
                admit(delayed,event(t-1,offset=60),trust=None,now=now)
            with self.assertRaises(Rejected):
                admit(delayed,event(t-1,offset=60),trust=replace(
                    CLOCK,effective_ms=CLOCK.effective_ms+60000),now=now)

    def test_quantization_envelope(self):
        # Independently enumerate phase and relative skew, including the two extremes.
        row = event(1)
        for phase in range(1000):
            for skew in (-250, 0, 250):
                for transport in (0, 1, 1000, 12000, 15000, 60000):
                    now = 1000 + phase + transport + skew
                    if phase + transport + skew + 250 >= 15000:
                        with self.assertRaises(Rejected):
                            WIDE.age(row,now)
                    else:
                        lo, hi = WIDE.age(row,now)
                        self.assertTrue(lo <= transport <= hi < 15000)


if __name__ == "__main__":
    unittest.main()

"""Stand RTC feasibility. Only archived maps, invented data and timing.

No request generation, connection, setting, or time adjustment. A candidate
length is a necessary distinction in the restricted lab model only. It is
never used to certify an actual route, stream boundary or capture instant.
"""
import unittest

from check_oshsky_clock_offset import worst_radius
from oshsky_gateway_lab.clock_offset import Probe, estimate
from oshsky_gateway_lab.station_rtc import calendar, millis, Rejected
from test_oshsky_fast_lengths import (
    GROUPS, PRESSURE_RUN, V4, fixture, read_fixture, split_history,
)


RTC = set(range(4128, 4136))  # six calendar fields, weekday, packed hour/minute
SHAPES = {5 + 2 * words for words in (6, 7, 8)}


class StandClock(unittest.TestCase):
    def test_current_map_does_not_establish_calendar_access(self):
        used = {i for start, count in GROUPS.items() for i in range(start, start+count)}
        self.assertEqual((len(GROUPS), min(used), max(used)), (18, 720, 3799))
        self.assertFalse(used & RTC)
        # Default R0..4167 and an alternative identity window on R0..3839
        # explain every V4 address equally well. Only one includes the RTC.
        self.assertTrue(used | RTC <= set(range(4168)))
        self.assertTrue(used <= set(range(3840)))
        self.assertFalse(RTC & set(range(3840)))

    def test_only_clock_words_and_possible_old_sizes(self):
        self.assertEqual(SHAPES - V4, {19, 21})
        self.assertEqual(SHAPES - V4 - split_history(), {19})
        self.assertFalse(SHAPES - V4 - PRESSURE_RUN)
        self.assertEqual(GROUPS[3120], 6)

    def test_repeated_good_calendar_does_not_identify_the_exchange(self):
        # Invented fields already normalized to binary, Sunday=0 in this model.
        stamp = (55, 59, 23, 31, 12, 26, 4)
        payload = fixture(*stamp)
        self.assertEqual(len(payload), 19)
        fields = read_fixture(payload, 19, V4)
        dt = calendar(fields[:6])
        self.assertEqual(dt.isoweekday() % 7, fields[6])
        with self.assertRaises(Rejected):
            read_fixture(payload, 19, None)
        with self.assertRaises(Rejected):
            read_fixture(payload, 19, V4 | {19})
        with self.assertRaises(Rejected):
            read_fixture(payload[:-1] + bytes([payload[-1] ^ 1]), 19, V4)
        # Same seven words, valid checksum, calendar and weekday. Either
        # fresh with aligned clocks, or one minute old with a fast PLC.
        now = millis(dt, 0)
        for minutes_fast in (0, 1):
            captured = now + 165 - minutes_fast*60000
            clock = captured + minutes_fast*60000
            self.assertEqual(clock // 1000 * 1000, now)
        with self.assertRaisesRegex(Rejected, "unverified"):
            estimate([Probe(now, now+330, now, 1)], preparation_ms=0, drift_ppm=0)

    def test_phase_budget_even_with_ideal_pairing(self):
        # At a simulated constant 330 ms RTT the best worst-case bound
        # from two reads with any separation is still wider than 250 ms.
        first = (0, 330)
        self.assertEqual(worst_radius([first]), 665)
        radii = [worst_radius([first, (s, s+330)]) for s in range(1000, 2000)]
        self.assertEqual(min(radii), 415)
        self.assertEqual([i for i, r in enumerate(radii) if r == 415], [499, 500, 501])
        self.assertEqual(worst_radius([first], preparation_ms=100), 715)

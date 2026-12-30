"""All stamps and captures are synthetic, including those across midnight."""
from dataclasses import replace
from itertools import product
import unittest

from check_oshsky_clock_offset import worst_radius
from oshsky_gateway_lab.clock_offset import Probe, Rejected, estimate, minimum_age_ms
from oshsky_gateway_lab.station_rtc import admit
from test_oshsky_station_rtc import CLOCK, event


def series(*, period=1050, rtt=200, split=100, offset=60000, age=0, paired=True):
    # PC times relative to START. All calibration reads precede START.
    rows = []
    for i in range(20):
        s = (i - 20) * period
        t = (s + split - age + offset) // 1000 * 1000
        rows.append(Probe(s, s + rtt, t, 1, paired=paired))
    return rows


def fit(rows, age=0, ppm=0):
    return estimate(rows, preparation_ms=age, drift_ppm=ppm)


class ClockOffset(unittest.TestCase):
    def test_phase_diversity_and_asymmetry(self):
        self.assertEqual(fit(series()[:1]).radius, 600)
        self.assertEqual(fit(series(period=1000)).radius, 600)
        for split in (0, 10, 100, 190, 200):
            for delta in (-60001, -1, 0, 27, 60000):
                bound = fit(series(offset=delta, split=split))
                self.assertEqual(bound.radius, 125)
                self.assertLessEqual(abs(bound.midpoint - delta), bound.radius)
        self.assertEqual(fit(series(rtt=900, split=450)).radius, 475)

    def test_prepared_snapshot(self):
        result = fit(series(split=0, age=1000), age=1000)
        self.assertEqual(result.radius, 625)
        self.assertTrue(result.lower <= 60000 <= result.upper)
        with self.assertRaises(Rejected):
            fit(series(), age=None)

    def test_unknown_queue_cannot_calibrate(self):
        timely = series(offset=0, paired=False)
        old = series(offset=60000, age=60000, paired=False)
        self.assertEqual(timely, old)
        with self.assertRaisesRegex(Rejected, "unverified"):
            fit(old)
        # Deliberately false premise. The two worlds give the same fit.
        wrongly_paired = [replace(p, paired=True) for p in old]
        wrong = fit(wrongly_paired)
        self.assertEqual(wrong.radius, 125)
        self.assertGreater(60000 - wrong.midpoint, 59000)
        wide = fit(wrongly_paired, age=60000)
        self.assertTrue(wide.lower <= 0 < 60000 <= wide.upper)
        self.assertEqual(minimum_age_ms(old[0], old[-1], drift_ppm=0), 0)

    def test_warning_for_growing_staleness(self):
        first = Probe(-100, 0, 60000, 1)
        later = Probe(69800, 70000, 70000, 1)
        self.assertEqual(minimum_age_ms(first, later, drift_ppm=0), 59001)
        self.assertEqual(minimum_age_ms(first, later, drift_ppm=20), 58998)
        fresh = replace(later, stamp=130000)
        self.assertEqual(minimum_age_ms(first, fresh, drift_ppm=20), 0)
        with self.assertRaises(Rejected):
            minimum_age_ms(first, replace(later, epoch=2), drift_ppm=0)

    def test_single_long_exchange_and_late_outlier(self):
        # No cherry-picking a window after a contradiction.
        for rtt in (12916, 13151):
            slow = Probe(0, rtt, 60000, 1, paired=True)
            self.assertEqual(fit([slow]).radius, (rtt + 1000)//2)
            self.assertEqual(fit(series() + [slow]).radius, 125)
            with self.assertRaises(Rejected):
                fit(series() + [replace(slow, stamp=0)])

    def test_monotonic_age_warning_covers_slow_and_fast_clocks(self):
        for rate, delay in product((-100, 0, 100), (0, 200, 3000, 60000)):
            end = 10000000
            capture = end - delay
            plc = capture + capture * rate // 1000000
            row = Probe(end-200, end, plc // 1000 * 1000, 1)
            low = minimum_age_ms(Probe(0, 0, 0, 1), row, drift_ppm=100)
            self.assertLessEqual(low, delay)
            if delay == 60000:
                self.assertGreater(low, 55000)

    def test_drift_over_two_hours(self):
        rows = [Probe(0, 0, 0, 1, True),
                Probe(7200000, 7200000, 7199000, 1, True)]
        with self.assertRaises(Rejected):
            fit(rows)
        self.assertEqual(fit(rows, ppm=100).lower, -720)

    def test_invalid_series_and_epoch_change(self):
        rows = series()
        for change in (dict(stamp=rows[-1].stamp + 3000), dict(epoch=2),
                       dict(sent=rows[-2].received - 1), dict(paired=False)):
            with self.assertRaises(Rejected):
                fit(rows[:-1] + [replace(rows[-1], **change)])
        with self.assertRaises(Rejected):
            replace(rows[0], stamp=1)
        for ppm in (None, -1, True, 1000000):
            with self.assertRaises(Rejected):
                fit(rows, ppm=ppm)
        with self.assertRaises(Rejected):
            fit([])
        with self.assertRaises(ValueError):
            worst_radius([])

    def test_worst_case_against_exhaustive_capture_times(self):
        times = [(0, 1), (499, 501), (1460, 1461)]
        for age in (0, 1):
            maximum = 0
            for delta in range(1000):
                possible = [range((s-age+delta)//1000, (r+delta)//1000+1)
                            for s, r in times]
                for stamps in product(*possible):
                    rows = [Probe(s, r, t*1000, 1, True)
                            for (s, r), t in zip(times, stamps)]
                    b = fit(rows, age)
                    self.assertTrue(b.lower <= delta <= b.upper)
                    maximum = max(maximum, b.radius)
            self.assertEqual(worst_radius(times, age), maximum)

    def test_independent_reference_then_holdout_across_midnight(self):
        # Disjoint calibration and data frames. Each test branch starts
        # with an independently trusted previous image in this boot.
        for compact, offset in product((True, False), (0, 60)):
            b = fit(series(offset=offset*1000), ppm=20)
            trust = replace(CLOCK, mono_ms=b.at, drift_ppm=20,
                            effective_ms=CLOCK.effective_ms + b.at + b.midpoint,
                            uncertainty_ms=b.radius)
            prev = event(0, offset=offset, compact=compact)
            for t in range(1, 21):
                row = event(t, offset=offset, compact=compact)
                _, value = admit(row, prev, trust=trust, now=t*1000 + 200)
                self.assertEqual(value, 278)
                prev = row
            prev = event(0, offset=offset, compact=compact)
            for t in range(1, 21):
                row = event(t, offset=offset, compact=compact)
                with self.assertRaisesRegex(Rejected, "possibly late"):
                    admit(row, prev, trust=trust, now=t*1000 + 60200)
            with self.assertRaisesRegex(Rejected, "clock trust"):
                admit(event(1, offset=offset, compact=compact), prev, trust=trust,
                      now=b.at + trust.lifetime_ms)

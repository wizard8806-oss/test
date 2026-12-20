"""Offline contract tests for the TEST_ONLY LAB_A to LAB_B sample transfer.

The legacy predicate follows the saved PhoneTimer for numeric, parseable
timestamps. The candidate requires an independently known active run and a
full timestamp from the writer. It is not an installed SCADA script.
"""
from datetime import datetime, timedelta
from unittest import TestCase, main


def legacy(now, stamp, seq, end):
    if not seq or end != "END" + seq or len(stamp) != 8:
        return False
    age = (now - datetime.combine(now.date(), datetime.strptime(stamp, "%H:%M:%S").time())).total_seconds()
    if age < -86380:
        age += 86400
    return 0 <= age < 15


def candidate(now, active, last, frame):
    if len(frame) != 14:
        return False
    run, seq, stamp = frame[:3]
    if not active or run != active or not seq.isascii() or not seq.isdecimal():
        return False
    if not 1 <= len(seq) <= 19 or int(seq) <= last or frame[-1] != "END" + run + "/" + seq:
        return False
    if frame[-2] not in {"OK", "LINK4", "RADIO", "PRESS", "FAULT4"}:
        return False
    try:
        when = datetime.strptime(stamp, "%Y%m%d%H%M%S")
        start = datetime.strptime(run, "%Y%m%d%H%M%S")
    except ValueError:
        return False
    return start <= when and timedelta(0) <= now - when < timedelta(seconds=15)


class Replay(TestCase):
    def test_legacy_alias(self):
        today = datetime(2026, 12, 20, 12, 0, 0)
        yesterday = today - timedelta(days=1)
        self.assertTrue(legacy(today, yesterday.strftime("%H:%M:%S"), "8", "END8"))
        self.assertFalse(legacy(today, "11:59:45", "8", "END8"))

    def test_ingress(self):
        now = datetime(2026, 12, 20, 0, 0, 3)
        run = "20261218235959"
        def sample(age, seq="8", origin=run):
            stamp = (now - timedelta(seconds=age)).strftime("%Y%m%d%H%M%S")
            return [origin, seq, stamp] + ["fixture"] * 9 + ["OK", "END" + origin + "/" + seq]
        for age in (0, 1, 4, 14):
            self.assertTrue(candidate(now, run, 7, sample(age)))
        for age in (-1, 15, 86400):
            self.assertFalse(candidate(now, run, 7, sample(age)))
        for bad in (sample(1)[:-1], sample(1, "7"), sample(1, "1"), sample(1, "bad"),
                    sample(1, origin="20261219000000"), sample(1)[:-1] + ["END7"],
                    sample(1)[:-2] + ["?", sample(1)[-1]]):
            self.assertFalse(candidate(now, run, 7, bad))
        self.assertTrue(candidate(now, "20261220000001", 0, sample(1, "1", "20261220000001")))


if __name__ == "__main__":
    main()

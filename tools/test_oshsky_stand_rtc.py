"""Stand RTC diagnostic on a virtual stream only, with synthetic calendars."""
from datetime import datetime, timedelta
from struct import unpack
import unittest

from oshsky_gateway_lab.association import SIZES
from oshsky_gateway_lab.drain_trials import framed
from oshsky_gateway_lab.stand_rtc import (
    Diagnostic, Format, Rejected, StandLease, interpret,
)
from oshsky_gateway_lab.zero_stream import valid_crc
from test_oshsky_fast_lengths import fixture


# Both are lab conventions, not settings read from the actual Stand.
BIN = Format("binary", 7)  # Sunday is zero
BCD = Format("bcd", 1)     # Monday is zero
END = (59, 59, 23, 31, 12, 26, 4)  # Thursday
NEW = (0, 0, 0, 1, 1, 27, 5)       # Friday
FRAME = fixture(*END)


class Gateway:
    def __init__(self, parts=((330, FRAME),), *, lose_at=None):
        self.parts = parts
        self.queries = []
        self.token = StandLease()
        self.lose_at = lose_at
        self.position = 0

    def stand_lease(self):
        return None if self.position == self.lose_at else self.token

    def exchange(self, query):
        self.queries.append(query)
        for now, part in self.parts:
            self.position += 1
            yield now, part
        self.position += 1


def trial(parts):
    return Diagnostic(SIZES, BIN).read_once(Gateway(parts))


class StandRTC(unittest.TestCase):
    def test_fixed_single_read_and_no_clock_trust(self):
        source = Gateway()
        read = Diagnostic(SIZES, BIN)
        result = read.read_once(source)
        self.assertEqual(result.words, END)
        self.assertEqual(result.elapsed_ms, 330)
        self.assertTrue(result.weekday_checked)
        self.assertEqual(result.freshness, "unknown")
        with self.assertRaises(Rejected):
            read.read_once(source)
        query, = source.queries
        self.assertEqual(unpack(">BBHH", query[:-2]), (1, 3, 4128, 7))
        self.assertTrue(valid_crc(query))

    def test_incomplete_or_conflicting_history(self):
        gateway = Gateway()
        for history in (None, [19], [18]):
            with self.assertRaises(Rejected):
                Diagnostic(history).read_once(gateway)
        for other in (None, True, "other", object()):
            gateway.token = other
            with self.assertRaises(Rejected):
                Diagnostic(SIZES).read_once(gateway)
        self.assertFalse(gateway.queries)

    def test_loss_consumes_attempt(self):
        source = Gateway([])
        read = Diagnostic(SIZES)
        with self.assertRaises(Rejected):
            read.read_once(source)
        self.assertIn(19, read.history)
        for same in (read, Diagnostic(read.history)):
            with self.assertRaises(Rejected):
                same.read_once(source)
        self.assertEqual(len(source.queries), 1)

    def test_lease_loss_even_for_one_check(self):
        parts = [(100+i, bytes([b])) for i, b in enumerate(FRAME)]
        for position in range(len(parts)+2):
            gateway = Gateway(parts, lose_at=position)
            with self.assertRaises(Rejected):
                Diagnostic(SIZES).read_once(gateway)
            self.assertEqual(len(gateway.queries), int(position != 0))

        class Changed(Gateway):
            def exchange(self, query):
                self.token = StandLease()
                yield from super().exchange(query)
        with self.assertRaises(Rejected):
            Diagnostic(SIZES).read_once(Changed())

    def test_fragmentation_and_deadline(self):
        for i in range(1, len(FRAME)):
            value = trial([(1, FRAME[:i]), (4999, FRAME[i:])])
            self.assertEqual(value.elapsed_ms, 4999)
            for a, b in ((0, 5000), (2, 1)):
                with self.assertRaises(Rejected):
                    trial([(a, FRAME[:i]), (b, FRAME[i:])])
            with self.assertRaises(Rejected):
                trial([(0, FRAME[:i])])
        self.assertEqual(trial((i, bytes([v])) for i, v in enumerate(FRAME)).words, END)

    def test_bad_frame_or_extra_input(self):
        for bad in (b"", framed(bytes([1, 0x83, 2])), fixture(*END[:-1]),
                    framed(bytes([2])+FRAME[1:-2]), framed(bytes([1, 4])+FRAME[2:-2]),
                    b"\x00"+FRAME, FRAME+b"\x00", FRAME*2):
            with self.assertRaises(Rejected):
                trial([(1, bad)])
        for extra in (b"\x00", FRAME):
            with self.assertRaises(Rejected):
                trial([(1, FRAME), (2, extra)])
        with self.assertRaises(Rejected):
            trial([(1, b"\x00"), (2, FRAME)])
        for i in range(8*len(FRAME)):
            altered = bytearray(FRAME)
            altered[i//8] ^= 1 << (i%8)
            with self.assertRaises(Rejected):
                trial([(10, bytes(altered))])

    def test_unknown_format_is_not_confirmation(self):
        data = fixture(0x15, 0, 0, 1, 1, 0x26, 4)
        result = Diagnostic(SIZES).read_once(Gateway([(10, data)]))
        self.assertEqual({c.stamp for c in result.candidates},
                         {datetime(2038, 1, 1, 0, 0, 21), datetime(2026, 1, 1, 0, 0, 15)})
        self.assertFalse(result.weekday_checked)
        only_one = Diagnostic(SIZES).read_once(Gateway())
        self.assertEqual(len(only_one.candidates), 1)
        self.assertFalse(only_one.weekday_checked)
        with self.assertRaises(Rejected):
            interpret((0, 0, 0, 31, 2, 26, 0))

    def test_all_dates_and_wrong_weekdays(self):
        start = datetime(2000, 1, 1)
        for i in range((datetime(2100, 1, 1) - start).days):
            dt = start + timedelta(days=i)
            fields = (0, 0, 0, dt.day, dt.month, dt.year-2000)
            binary = fields + (dt.isoweekday() % 7,)
            bcd = tuple(16*(v//10) + v%10 for v in fields) + (dt.weekday(),)
            self.assertEqual(interpret(binary, BIN)[0].stamp, dt)
            self.assertEqual(interpret(bcd, BCD)[0].stamp, dt)
        for day in set(range(7)) - {END[-1]}:
            with self.assertRaisesRegex(Rejected, "weekday mismatch"):
                trial([(25, fixture(*END[:-1], day))])

    def test_invalid_fields_and_encoding(self):
        for i, bad in enumerate((60, 60, 24, 32, 13, 100, 7)):
            words = list(END)
            words[i] = bad
            with self.assertRaises(Rejected):
                trial([(100, fixture(*words))])
        for words in ((0, 0, 0, 29, 2, 26, 0), (256, *END[1:]), (0x1a, *NEW[1:])):
            with self.assertRaises(Rejected):
                interpret(words, BCD if words[0] == 0x1a else BIN)
        for mode in (("auto", 1), ("binary", 0), ("bcd", 8)):
            with self.assertRaises(Rejected):
                Format(*mode)

    def test_rollover_and_plausible_torn_or_stale_words(self):
        def check(words):
            row = trial([(330, fixture(*words))])
            self.assertEqual(row.freshness, "unknown")
            return row.candidates[0].stamp

        before, after = check(END), check(NEW)
        self.assertEqual(after-before, timedelta(seconds=1))
        # A matching weekday cannot distinguish a split capture or replay.
        self.assertEqual(check((END[0], *NEW[1:]))-after, timedelta(seconds=59))
        self.assertEqual(check(END), before)

    def test_all_nonempty_fragment_partitions(self):
        # Each of the 18 byte boundaries can independently split the frame.
        def partition(mask):
            start = 0
            for i in range(1, len(FRAME)):
                if mask & (1 << (i-1)):
                    yield i, FRAME[start:i]
                    start = i
            yield len(FRAME), FRAME[start:]

        for mask in range(1 << (len(FRAME)-1)):
            self.assertEqual(trial(partition(mask)).words, END)

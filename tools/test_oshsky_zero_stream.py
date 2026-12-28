"""Offline tests. Recorded response sizes only, artificial queries and values."""
import struct
import unittest

from oshsky_gateway_lab.zero_stream import ReadStream, Rejected
from oshsky_modbus_readonly import crc16


# V4, including two consecutive one-word reads. No recorded payloads.
SIZES = (13, 57, 45, 57, 9, 23, 7, 7, 37, 15, 7, 57, 39, 9, 17, 41, 25, 45)
LEAD = bytes(1)


def framed(data):
    return data + crc16(data).to_bytes(2, "little")


def request(words=4, start=100, unit=1, function=3):
    return framed(struct.pack(">BBHH", unit, function, start, words))


def response(words=4, value=3072):
    return framed(bytes((1, 3, 2 * words)) + struct.pack(">H", value) * words)


def pending(n=4):
    stream = ReadStream()
    stream.request(request(n), 0)
    return stream


class TestReadStream(unittest.TestCase):
    def test_all_partitions_of_four_words(self):
        good = response()
        for prefix in (b"", LEAD):
            frame = prefix + good
            # Every subset of the internal boundaries is one TCP partition.
            for cuts in range(1 << (len(frame) - 1)):
                stream = pending()
                start = 0
                for end in range(1, len(frame)):
                    if cuts & (1 << (end - 1)):
                        self.assertIsNone(stream.reply(frame[start:end], end))
                        start = end
                self.assertEqual(stream.reply(frame[start:], len(frame)), good)

    def test_v4_all_splits_and_prefixes(self):
        checks = 0
        for i, size in enumerate(SIZES):
            words = (size - 5) // 2
            query = request(words, 100 + i * 30)
            good = response(words)
            self.assertEqual(len(good), size)
            for prefix in (b"", LEAD):
                whole = prefix + good
                for cut in range(1, len(whole)):
                    stream = ReadStream()
                    self.assertIsNone(stream.request(query[:3], 0))
                    self.assertEqual(stream.request(query[3:], 1), query)
                    self.assertIsNone(stream.reply(whole[:cut], 78))
                    self.assertEqual(stream.reply(whole[cut:], 390), good)
                    checks += 1
        self.assertEqual(checks, 1002)

    def test_byte_stream_with_no_packet_boundaries(self):
        stream = ReadStream()
        now = 0
        # Last CRC byte is zero in the first frame.
        self.assertEqual(response(1, 240)[-1], 0)
        for words, value in [(1, 240), (125, 0), (4, 3072), (2, 65535)]:
            for prefix in (b"", LEAD):
                query = request(words)
                for b in query[:-1]:
                    self.assertIsNone(stream.request(bytes([b]), now))
                    now += 1
                self.assertEqual(stream.request(query[-1:], now), query)
                frame = response(words, value)
                for b in prefix + frame[:-1]:
                    self.assertIsNone(stream.reply(bytes([b]), now))
                    now += 1
                self.assertEqual(stream.reply(frame[-1:], now), frame)
                now += 1

    def test_complete_frame_with_or_without_prefix(self):
        for prefix in (LEAD, b""):
            self.assertEqual(pending().reply(prefix + response(), 4999), response())
            exception = framed(bytes([1, 0x83, 2]))
            self.assertEqual(pending().reply(prefix + exception, 20), exception)
            with self.assertRaises(Rejected):
                pending().reply(prefix + exception + LEAD, 20)

    def test_no_general_noise_skipping(self):
        for b in range(1, 256):
            with self.assertRaises(Rejected):
                pending().reply(bytes([b]) + response(), 20)
        for frame in (LEAD * 2 + response(), LEAD + response()[1:],
                      response() + response(), response() + LEAD, b""):
            with self.assertRaises(Rejected):
                pending().reply(frame, 10)

    def test_bad_fields_and_crc(self):
        good = response()
        invalid = [good[:-1] + bytes([good[-1] ^ 1])]
        for pos, value in [(0, 2), (1, 4), (2, 6)]:
            body = bytearray(good[:-2])
            body[pos] = value
            invalid.append(framed(bytes(body)))
        for frame in invalid:
            for prefix in (b"", LEAD):
                stream = pending()
                with self.assertRaises(Rejected):
                    stream.reply(prefix + frame, 200)
                self.assertTrue(stream.closed)
                with self.assertRaises(Rejected):
                    stream.reply(good, 250)

    def test_reject_unexpected_client_input(self):
        for query in (request(0), request(126), request(2, 65535), request(unit=0),
                      request(unit=2), request() + request(), request()[:-2] + bytes(2), b""):
            with self.assertRaises(Rejected):
                ReadStream().request(query, 0)
        for fn in range(256):
            if fn != 3:
                with self.assertRaises(Rejected):
                    ReadStream().request(request(function=fn), 0)
        stream = pending()
        stream.reply(LEAD, 78)
        with self.assertRaises(Rejected):
            stream.request(request(), 200)
        with self.assertRaises(Rejected):
            stream.reply(response(), 390)

    def test_silence_and_late_data(self):
        for first in (b"", LEAD, LEAD + response()[:-1]):
            stream = pending()
            if first:
                self.assertIsNone(stream.reply(first, 4999))
            with self.assertRaisesRegex(Rejected, "timeout"):
                stream.tick(5000)
            with self.assertRaises(Rejected):
                stream.request(request(), 5100)
            with self.assertRaises(Rejected):
                stream.reply(response(), 5200)
        stream = ReadStream()
        stream.request(request()[:1], 5)
        stream.request(request()[1:], 4000)
        with self.assertRaisesRegex(Rejected, "timeout"):
            stream.reply(response(), 5005)

    def test_evening_sequences_with_synthetic_contents(self):
        # (expected bytes, time of 00, time of body, later isolated byte).
        # Only times and sizes were recorded. No new request is assumed here.
        windows = ((25, 84, 351, None), (23, None, 7537, None),
                   (45, 78, 360, 6158), (57, 109, 345, 1314),
                   (57, 78, 390, 9220), (13, 62, 312, None),
                   (7, None, 6243, None))
        for size, first, when, extra in windows:
            words = (size - 5) // 2
            body = response(words)
            stream = pending(words)
            if first is None:
                with self.assertRaisesRegex(Rejected, "timeout"):
                    stream.reply(body, when)
                continue
            self.assertIsNone(stream.reply(LEAD, first))
            self.assertEqual(stream.reply(body, when), body)
            if extra is not None:
                with self.assertRaisesRegex(Rejected, "unsolicited"):
                    stream.reply(LEAD, extra)
            # The same timing and byte count do not establish a valid CRC.
            stream = pending(words)
            stream.reply(LEAD, first)
            with self.assertRaisesRegex(Rejected, "CRC"):
                stream.reply(body[:-1] + bytes([body[-1] ^ 1]), when)

    def test_no_replay_outside_a_request(self):
        stream = pending()
        stream.reply(response(), 200)
        with self.assertRaises(Rejected):
            stream.reply(response(), 201)
        stream = pending()
        stream.reply(LEAD, 20)
        with self.assertRaises(Rejected):
            stream.reply(response(), 19)

    def test_same_size_stale_reply_is_ambiguous(self):
        # A real limitation: a valid duplicate arriving *after* the next
        # request has no starting register or transaction id to distinguish it.
        stream = pending(1)
        old = response(1, 55)
        stream.reply(old, 100)
        stream.request(request(1, 200), 110)
        self.assertEqual(stream.reply(LEAD + old, 120), old)
        with self.assertRaisesRegex(Rejected, "unsolicited"):
            stream.reply(response(1, 56), 140)

    def test_delayed_duplicates_across_the_v4_cycle(self):
        # One duplicate from each other position, not an estimate of likelihood.
        accepted = []
        for old, a in enumerate(SIZES):
            for current, b in enumerate(SIZES):
                if old == current:
                    continue
                stream = pending((a - 5) // 2)
                stale = response((a - 5) // 2, old)
                stream.reply(stale, 50)
                stream.request(request((b - 5) // 2, 200), 60)
                self.assertIsNone(stream.reply(LEAD, 70))
                if a != b:
                    with self.assertRaises(Rejected):
                        stream.reply(stale, 80)
                else:
                    self.assertEqual(stream.reply(stale, 80), stale)
                    accepted.append((old + 1, current + 1))
        self.assertEqual(len(accepted), 16)
        self.assertEqual([(i, j) for i, j in accepted if i % len(SIZES) + 1 == j], [(7, 8)])

    def test_two_night_gaps_and_the_cost_of_a_two_read_guard(self):
        # Inputs from the two gaps are ONLY sizes and times. A guard blocking
        # both ambiguous sizes would also discard both legitimate examples.
        for history, pos, first, gap, duplicate in [
                ((57, 45, 57, 9, 23, 7), 8, 125, 172, 1),
                ((41, 25, 45, 13, 57, 45), 4, 78, 297, 2)]:
            matches = [i for i in range(len(SIZES))
                       if (SIZES + SIZES)[i+12:i+18] == history]
            self.assertEqual(matches, [pos - 1])
            n = (SIZES[pos - 1] - 5) // 2
            previous = [response((size - 5) // 2, i) for i, size in enumerate(history)]
            fresh = response(n)
            self.assertEqual(len(fresh), len(previous[-duplicate]))
            self.assertNotEqual(fresh, previous[-duplicate])
            for candidate in (fresh, previous[-1], previous[-2]):
                stream = ReadStream()
                for i, data in enumerate(previous):
                    stream.request(request((len(data) - 5) // 2, 100 + 30*i), 2*i)
                    self.assertEqual(stream.reply(data, 2*i+1), data)
                stream.request(request(n, 720), 100)
                self.assertIsNone(stream.reply(LEAD, 100 + first))
                if len(candidate) != len(fresh):
                    with self.assertRaises(Rejected):
                        stream.reply(candidate, 100 + first + gap)
                    continue
                self.assertEqual(stream.reply(candidate, 100 + first + gap), candidate)
                if pos == 8:
                    # Hypothesis only: no intervening Tx, synthetic extra byte.
                    with self.assertRaisesRegex(Rejected, "unsolicited"):
                        stream.reply(LEAD, 100 + first + gap + 1174)


if __name__ == "__main__":
    unittest.main()

"""Synthetic pressure samples for the retry-length experiment. No live reads."""
from collections import Counter
import csv
import struct
import unittest

from check_oshsky_pressure_pair import BINDINGS, blocks, frame
from oshsky_gateway_lab.pressure_retry import Lengths, Pressure, START, observe
from oshsky_gateway_lab.zero_stream import Rejected


V4 = {2 * count + 5 for _, count in blocks({})}


def pressure(size, value, channel=2, quality=1):
    words = {2300: 12, 2301: 4, 2302: value, 2303: quality, 2304: 3, 2306: 2, 2308: channel}
    start = 2309 - (size - 5) // 2
    data = b"".join(struct.pack(">H", words.get(i, 0)) for i in range(start, 2309))
    return frame(bytes([1, 3, len(data)]) + data)


def splits(data):
    yield [(310, data)]
    for index in range(1, len(data)):
        yield [(310, data[:index]), (551, data[index:])]
    yield [(310 + i, data[i:i+1]) for i in range(len(data))]


def read(chunks, size=19, previous=V4, aligned=True):
    return observe(chunks, size=size, previous=previous, aligned=aligned)


class RetryTests(unittest.TestCase):
    def test_pressure_shapes_and_conflicts(self):
        self.assertIn((2300, 9), blocks({}))
        self.assertEqual(START, {5 + 2 * (2309 - i): i for i in (2300, 2301, 2302)})
        self.assertEqual(set(START) & V4, {23})
        with (BINDINGS.parent / "fc03.csv").open(encoding="utf-8-sig") as f:
            split = {(int(r["pdu"]), int(r["words"])) for r in csv.DictReader(f)
                     if r["scheme"] == "split"}
        self.assertIn((2200, 8), split)
        history = Lengths(V4 | {5 + 2 * n for _, n in split})
        self.assertEqual(history.reserve(aligned=True)[0], 19)
        with self.assertRaises(Rejected):
            history.reserve(aligned=True)

    def test_one_old_length_then_two_unused_lengths(self):
        history = Lengths([])
        self.assertEqual(history.reserve(aligned=True), (23, frozenset()))
        self.assertEqual(history.reserve(aligned=True)[0], 19)
        size, past = history.reserve(aligned=True)
        self.assertEqual((size, past), (21, {19, 23}))
        data = pressure(19, 287) + pressure(23, 306) + pressure(21, 261)
        for chunks in splits(data):
            self.assertEqual(read(chunks, size, past).centibar, 261)
        with self.assertRaises(Rejected):
            history.reserve(aligned=True)

    def test_framing_matrix(self):
        for size in (19, 21):
            totals = Counter()
            for same in (False, True):
                for prefix in (b"", b"\x00"):
                    old = prefix + pressure(23, 272 if same else 294, 2)
                    new = prefix + pressure(size, 272 if same else 315, 2)
                    for kind, payload in (("old", old), ("new", new),
                                          ("old first", old+new), ("new first", new+old)):
                        for chunks in splits(payload):
                            totals[kind] += 1
                            if kind == "old":
                                with self.assertRaises(Rejected):
                                    read(chunks, size)
                            else:
                                result = read(chunks, size)
                                # Even if the pressures agree, the time must refer
                                # to the last byte of the new block, never the old.
                                remaining = len(new) if kind == "new first" else len(payload)
                                for at, part in chunks:
                                    remaining -= len(part)
                                    if remaining <= 0:
                                        break
                                self.assertEqual(result, Pressure(272 if same else 315, 2, at))
            self.assertEqual(totals, {"old": 98, "new": 4*size+6,
                                      "old first": 4*(size+25), "new first": 4*(size+25)})

    def test_other_registers_not_reused_and_receipt_not_refreshed(self):
        for size in START:
            valid = pressure(size, 303, 1)
            self.assertEqual(read([(302, valid)], size, set()), Pressure(303, 1, 302))
            for bad in (pressure(size, 1601), pressure(size, 12, 0),
                        pressure(size, 51, 3), pressure(size, 280, quality=0)):
                with self.assertRaisesRegex(Rejected, "quality"):
                    read([(301, bad)], size, set())
        delayed = pressure(23, 272)
        self.assertEqual(read([(315, pressure(19, 310)), (4500, delayed)]).received_ms, 315)

    def test_block_reuse_even_with_correct_crc(self):
        # A-B-A: even the complete payload can be the same for the two A replies.
        first = pressure(23, 272)
        for old in ({23}, {23, 19}, None):
            with self.assertRaises(Rejected):
                read([(310, first)], 23, old)
        with self.assertRaises(Rejected):
            read([(310, pressure(21, 272))], 21, {23, 21})
        # Negative control: pretending there was no earlier A admits the stale data.
        self.assertEqual(read([(310, first)], 23, {19}).centibar, 272)

    def test_no_search_inside_damaged_or_unaligned_frames(self):
        inner = pressure(19, 299)
        outer = frame(bytes([1, 3, 32]) + inner + bytes(13))
        self.assertEqual(len(outer), 37)
        for chunks in splits(outer):
            with self.assertRaises(Rejected):
                read(chunks)
        for chunks in splits(outer + pressure(19, 236)):
            self.assertEqual(read(chunks).centibar, 236)
        with self.assertRaises(Rejected):
            Lengths(V4).reserve(aligned=None)
        for chunks in splits(outer[3:22]):
            with self.assertRaises(Rejected):
                read(chunks, aligned=False)
            # Simulate loss of the outer frame and a false boundary assertion.
            self.assertEqual(read(chunks).centibar, 299)

    def test_corruption_duplicates_and_deadline(self):
        a, b = pressure(23, 272), pressure(19, 311)
        for data in (a[:-1]+b, a[:-1]+bytes([a[-1]^1])+b, b+b, b+a+b, a+a+b,
                     b+a[:12], b+b"\0", frame(bytes([1, 0x83, 2]))+b, b"\0\0"+b,
                     frame(bytes([2])+b[1:-2]), frame(bytes([1, 4])+b[2:-2]),
                     frame(bytes([1, 3, 13])+bytes(13)), pressure(21, 311)+b):
            with self.assertRaises(Rejected):
                read([(320, data)])
        for seq in ([(0, b"\0"), (1501, b)], [(201, a), (4999, b[:-1]), (5000, b[-1:])],
                    [(100, a), (99, b)], [(301, b"")]):
            with self.assertRaises(Rejected):
                read(seq)
        self.assertEqual(read([(100, b"\0"), (1600, b)]).centibar, 311)
        self.assertEqual(read([(4700, a), (4999, b)]).centibar, 311)

"""Reproducible tests for the pressure pair on an in-memory RTU only."""
import struct
import unittest

from check_oshsky_pressure_pair import (
    FIRST, R2, MemoryRTU, Pair, ProtocolError, blocks, evaluate, example, frame, scan,
)
from prepare_oshsky_pair_opc import pair_profile, read_nodes
from test_oshsky_pair_opc import profile


class Projection(unittest.TestCase):
    def test_reference_cycle_and_coverage(self):
        def timing(nodes):
            for node in nodes:
                node["device"]["RepeatCountForWrite"] = "3"
        tags = read_nodes(pair_profile(profile(timing)))[0]["device"]["tag"]
        self.assertEqual(len(tags), 119)
        original = [(int(t["Address"]), 2 if t["TypeInDevice"] == "uint32" else 1) for t in tags]
        self.assertEqual([5 + length * 2 for _, length in blocks({})],
                         [13, 57, 45, 57, 9, 23, 7, 7, 37, 15, 7, 57, 39, 9, 17, 41, 25, 45])
        for extra, size, pairs in (({}, 654, 18), (FIRST, 729, 21), (R2, 747, 21)):
            with self.subTest(size=size):
                plan = blocks(extra)
                self.assertEqual(len(plan), pairs)
                self.assertEqual(sum(13 + 2 * count for _, count in plan), size)
                fields = original + [(start, 1) for start in extra.values()]
                self.assertEqual(len(set(fields)), 119 + len(extra))
                words = {i: i + 1000 for start, length in fields for i in range(start, start + length)}
                bus = MemoryRTU(words)
                received = scan(bus, plan)
                self.assertEqual(bus.requests, list(plan))
                self.assertEqual(len(received), sum(count for _, count in plan))
                for start, width in fields:
                    self.assertEqual(sum(a <= start and start + width <= a + n for a, n in plan), 1)
                self.assertLessEqual(words.items(), received.items())

    def test_late_pressure_response_where_membership_expected(self):
        self.assertEqual(blocks(FIRST)[:2], ((120, 4), (720, 4)))
        self.assertEqual(blocks(R2)[:2], ((120, 13), (720, 4)))
        # RTU FC03 carries no starting address in the response. Same unit,
        # function, byte count and valid CRC cannot establish provenance.
        short = frame(struct.pack(">BBB4H", 1, 3, 8, 266, 0, 290, 0))
        long = frame(struct.pack(">BBB13H", 1, 3, 26, 266, 0, 290, 0, *([0] * 6), 1, 0, 266))
        self.assertEqual(scan(MemoryRTU({}, late=short), [(720, 4)])[720], 266)
        with self.assertRaisesRegex(ProtocolError, "byte count"):
            scan(MemoryRTU({}, late=long), [(720, 4)])
        # The grouping cannot protect against a late reply to the SAME request.
        self.assertEqual(scan(MemoryRTU({}, late=long), [(120, 13)])[120], 266)
        counts = [n for _, n in blocks(R2)]
        self.assertTrue(all(a != b for a, b in zip(counts, counts[1:] + counts[:1])))

    def test_bad_crc_short_or_interrupted(self):
        for bad in (b"", b"\x01", b"\x01\x03\x1a" + bytes(28)):
            with self.subTest(bad=bad), self.assertRaises(ProtocolError):
                scan(MemoryRTU({}, late=bad), blocks(R2))

    def test_timeout_during_last_group_requires_a_fresh_pair(self):
        class DroppedGroup(MemoryRTU):
            def recv(self, n):
                if self.requests[-1][0] == 6205:
                    raise TimeoutError
                return super().recv(n)

        with self.assertRaises(TimeoutError):
            scan(DroppedGroup(example()), blocks(R2))
        bus = MemoryRTU(example(250, 270, tick=14))
        first = scan(bus, blocks(R2))
        self.assertIsNone(evaluate(first, previous=None, age=6, interval=7).difference)
        bus.words = example(252, 264, tick=21)
        second = scan(bus, blocks(R2))
        self.assertEqual(evaluate(second, previous=first[2840], age=6, interval=7).difference, 12)


class Quality(unittest.TestCase):
    def read(self, sample=None, *, previous=0, age=6, interval=7):
        words = scan(MemoryRTU(example() if sample is None else sample), blocks(R2))
        return evaluate(words, previous=previous, age=age, interval=interval)

    def test_successive_cycles_and_clock_wrap(self):
        bus = MemoryRTU({})
        previous = None
        for t, p1, p2, source, diff in [(65529, 268, 292, 1, None), (0, 266, 290, 1, 24),
                                         (7, 264, 264, 2, 0), (14, 262, 230, 2, -32)]:
            bus.words = example(p1, p2, source, tick=t)
            words = scan(bus, blocks(R2))
            pair = evaluate(words, previous=previous, age=6, interval=7)
            self.assertEqual(pair.difference, diff)
            self.assertEqual((words[2304], words[130]), (2, source))
            previous = words[2840]
        self.assertEqual(bus.requests, list(blocks(R2)) * 4)

    def test_zero_range_and_uncalibrated_feedback(self):
        self.assertEqual(self.read(example(0, 1600)), Pair(0, 1600, "consistent"))
        self.assertEqual(self.read(example(1600, 0)).difference, -1600)
        self.assertEqual(self.read(example() | {6205: 0, 6215: 65535}), self.read())

    def test_map_freshness_and_restart(self):
        for change in ({2329: 0}, {2554: 31}, {3968: 0xA55A}, {2840: 0}, {2840: 60}):
            self.assertIsNone(self.read(example() | change).first)
        for args in (dict(age=15.01), dict(interval=16), dict(interval=-1), dict(previous=None)):
            self.assertIsNone(self.read(**args).difference)
        self.assertIsNone(evaluate({}, previous=5, age=6, interval=7).difference)
        self.assertEqual(self.read().difference, 24)

    def test_one_bad_channel_preserves_the_other(self):
        for change in ({2330: 1}, {121: 1}, {2510: 0}, {6212: 199}, {120: 1601}):
            result = self.read(example() | change)
            self.assertEqual((result.first, result.second, result.difference), (None, 290, None))
        for change in ({2330: 2}, {123: 1}, {2511: 3}, {6216: 1001}, {122: 1601}):
            result = self.read(example() | change)
            self.assertEqual((result.first, result.second, result.difference), (266, None, None))
        self.assertEqual(self.read(example() | {2330: 12}).difference, 24)

    def test_same_frame_and_different_frame_disagreement(self):
        self.assertEqual(self.read(example() | {132: 290}).status, "inconsistent selection")
        for change in ({2308: 2, 2302: 290}, {2302: 268}, {6216: 344}):
            result = self.read(example() | change)
            self.assertEqual(result.status, "different samples")
            self.assertIsNone(result.difference)
        for change in ({130: 0}, {130: 3}, {2303: 0}):
            self.assertIsNone(self.read(example() | change).difference)


if __name__ == "__main__":
    unittest.main()

"""Read-only V4 profile projections. All traffic stays in memory."""
import hashlib
from io import BytesIO
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from build_oshsky_bench_opc import descriptor
from check_oshsky_pressure_pair import MemoryRTU, scan
from oshsky_gateway_lab import build_late_profiles as lab
from oshsky_gateway_lab.association import SIZES, compare_cycle
from oshsky_gateway_lab.build_late_profiles import REGROUP, projected_blocks, tag_specs
from oshsky_gateway_lab.zero_stream import ReadStream, Rejected
from test_oshsky_bench_opc import archive
from test_oshsky_zero_stream import LEAD, request, response


class Regroup(unittest.TestCase):
    def test_compact_simulator_preserves_all_v4_requests(self):
        device = dict(NameInTree="Device1", RepeatConnection="10", tag=dict(NameInTree="MapVersion"))
        node = dict(NameInTree="codex", device=device, CharacterIntervalTCP="100", TimeOutConnection="10")
        source = archive(descriptor(dict(node=[node])))
        with patch.object(lab, "SOURCE", hashlib.sha256(source).hexdigest()):
            data = lab.build(source, lab.COMPACT)
            self.assertEqual(lab.verify(data, lab.COMPACT), hashlib.sha256(data).hexdigest())
            for timing in ((3, 100), (10, 400)):
                with self.assertRaises(ValueError):
                    lab.build(source, lab.COMPACT, *timing)
        with ZipFile(BytesIO(data)) as z:
            name, companion = z.namelist()
            root = lab.parse(z.read(name))
            other = z.read(companion)
        node = root["node"]
        device = node["device"]
        tags = device["tag"]
        self.assertEqual(len(tags), 31)
        self.assertEqual(sum(t["TypeInDevice"] == "uint32" for t in tags), 2)
        limit, gap = int(device["MaxCountHoldingsRegisters"]), int(device["MaxCountBreakInRegisters"])
        self.assertEqual((limit, gap), (26, 24))
        # Reconstruct only from serialized tags. The native driver still
        # needs to demonstrate this order before any fault injection.
        spans = []
        for tag in tags:
            start = int(tag["Address"])
            end = start + {"uint16": 1, "uint32": 2}[tag["TypeInDevice"]]
            if spans and start - spans[-1][1] <= gap and end - spans[-1][0] <= limit:
                spans[-1] = spans[-1][0], end
            else:
                spans.append((start, end))
        self.assertEqual(tuple((a, b-a) for a, b in spans), projected_blocks("V4"))
        for record, key, value in ((tags[-1], "Access", "ReadWrite"),
                                   (tags[0], "IsWriteRegister", "True"),
                                   (node, "IPPort", "50007"), (node, "R2ChannelEnable", "True"),
                                   (node, "EnableScript", "True"), (device, "StartNow", "True"),
                                   (device, "MaxCountHoldingsRegisters", "28"),
                                   (device, "MaxCountBreakInRegisters", "16")):
            with self.subTest(field=key), patch.dict(record, {key: value}):
                altered = BytesIO()
                with ZipFile(altered, "w") as z:
                    z.writestr(name, lab.encode(root).encode("cp1251"))
                    z.writestr(companion, other)
                with self.assertRaises(ValueError):
                    lab.verify(altered.getvalue(), lab.COMPACT)

    def test_isolated_mbp_round_trip(self):
        device = dict(NameInTree="Device1", RepeatConnection="10", tag=dict(NameInTree="MapVersion"))
        node = dict(NameInTree="codex", device=device, CharacterIntervalTCP="100", TimeOutConnection="10")
        source = archive(descriptor(dict(node=[node])))
        for case in REGROUP:
            with self.subTest(case=case):
                with patch.object(lab, "SOURCE", hashlib.sha256(source).hexdigest()):
                    data = lab.build(source, case)
                self.assertEqual(lab.verify(data, case), hashlib.sha256(data).hexdigest())
                with ZipFile(BytesIO(data)) as z:
                    root = lab.parse(z.read("Late_" + case + ".mbc"))
                tags = root["node"]["device"]["tag"]
                self.assertEqual([(int(t["Address"]), t["TypeInDevice"]) for t in tags], tag_specs(case))
                self.assertTrue(all(t["Access"] == "ReadOnly" for t in tags))
                with self.assertRaises(ValueError):
                    lab.verify(data, "mask" if case == "V4" else "V4")
                if case == "pulse_mask":
                    with patch.object(lab, "SOURCE", hashlib.sha256(source).hexdigest()):
                        fast = lab.build(source, case, 3)
                    lab.verify(fast, case, 3)
                    with ZipFile(BytesIO(fast)) as z:
                        changed = lab.parse(z.read("Late_pulse_mask.mbc"))
                    root["node"]["device"]["RepeatConnection"] = "3"
                    self.assertEqual(changed, root)
                    with self.assertRaises(ValueError):
                        lab.verify(fast, case, 10)
                else:
                    with self.assertRaises(ValueError):
                        lab.check_variant(case, 3, 100)
                with self.assertRaises(ValueError):
                    lab.check_variant(case, 3, 400)

    def test_preserve_coverage_and_boundaries(self):
        original = set(tag_specs("V4"))
        self.assertEqual(len(original), 119)
        for case, words, new in (("V4", 1, []), ("mask", 2, [2330]),
                                 ("pulse_mask", 3, [2328, 2330])):
            with self.subTest(case=case):
                tags = tag_specs(case)
                self.assertEqual(len(tags), 119 + len(new))
                self.assertEqual(set(tags), original | {(r, "uint16") for r in new})
                groups = projected_blocks(case)
                self.assertEqual(len(groups), 18)
                self.assertEqual(groups[3:5], ((2180, 26), (2206, 2)))
                sizes = tuple(5 + 2 * n for _, n in groups)
                self.assertEqual(sizes, SIZES[:6] + (5 + 2 * words,) + SIZES[7:])
                self.assertEqual(sum(sizes) + 8 * len(sizes), 654 + 2 * len(new))
                values = {}
                for address, kind in tags:
                    width = 2 if kind == "uint32" else 1
                    self.assertEqual(sum(a <= address and address + width <= a + n
                                         for a, n in groups), 1)
                    for r in range(address, address + width):
                        values[r] = r + 100
                bus = MemoryRTU(values)
                self.assertLessEqual(values.items(), scan(bus, groups).items())
                self.assertEqual(bus.requests, list(groups))

    def test_all_lags_on_fragmented_frames_including_wrap(self):
        # The receiver sees the pending query and reply bytes only. The test
        # oracle knows the lag and checks the result after the decision.
        for case in REGROUP:
            groups = projected_blocks(case)
            for prefix in (b"", LEAD):
                with self.subTest(case=case, prefix=bool(prefix)):
                    accepted = [[] for _ in range(19)]
                    for i, (_, words) in enumerate(groups):
                        for lag in range(19):
                            _, actual = groups[(i - lag) % 18]
                            stream = ReadStream()
                            stream.request(request(words, start=100 + 32 * i), 0)
                            if prefix:
                                self.assertIsNone(stream.reply(prefix, 125))
                            data = response(actual, value=1000 + lag)
                            self.assertIsNone(stream.reply(data[:2], 297))
                            try:
                                out = stream.reply(data[2:], 298)
                            except Rejected:
                                self.assertNotEqual(words, actual)
                                self.assertTrue(stream.closed)
                                with self.assertRaises(Rejected):
                                    stream.reply(response(words), 310)
                            else:
                                self.assertEqual(out, data)
                                self.assertEqual(words, actual)
                                accepted[lag].append(i + 1)
                    self.assertEqual(accepted[0], list(range(1, 19)))
                    self.assertEqual(accepted[18], accepted[0])
                    self.assertEqual(accepted[1], [8] if case == "V4" else [])
                    self.assertEqual(accepted[2], [4, 7] if case == "mask" else [4])
                    self.assertEqual(accepted[3], [3, 11])
                    wrong = sum(map(len, accepted[1:18]))
                    self.assertEqual(wrong, 12 if case == "pulse_mask" else 16)
                    sizes = tuple(5 + 2 * n for _, n in groups)
                    self.assertEqual(compare_cycle(0, sizes=sizes), (wrong, 18, 18, ()))

    def test_residual_cost_of_rejecting_ambiguous_replies(self):
        sizes = tuple(5 + 2 * n for _, n in projected_blocks("pulse_mask"))
        self.assertEqual(compare_cycle(1, sizes=sizes), (12, 18, 18, ()))
        self.assertEqual(compare_cycle(2, sizes=sizes), (10, 17, 17, (4,)))
        self.assertEqual(compare_cycle(17, sizes=sizes), (0, 9, 9, (2, 3, 4, 5, 8, 11, 12, 14, 18)))
        self.assertEqual(compare_cycle(2, sizes=sizes, leading_zero=False), (12, 18, 18, ()))
        with self.assertRaises(ValueError):
            compare_cycle(2, sizes=sizes[:-1])


if __name__ == "__main__":
    unittest.main()

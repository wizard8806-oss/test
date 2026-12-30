"""Private dual-branch MBP generation using synthetic configurations only."""
from contextlib import redirect_stdout
import hashlib
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from build_oshsky_bench_opc import descriptor
from oshsky_gateway_lab import build_late_profiles as lab
from oshsky_gateway_lab import midnight_profile as twin
from oshsky_gateway_lab.native_cycle import GROUPS
from test_oshsky_bench_opc import archive


def fixture():
    device = dict(NameInTree="Device1", Enabled="True", RepeatConnection="10",
                  ReadingInterval="1000", TReadingInterval="ms", BReadingInterval="0",
                  TBReadingInterval="ms", PreambulaEnable="False", tag=dict(NameInTree="MapVersion"))
    node = dict(NameInTree="codex", Enabled="True", device=device, CharacterIntervalTCP="100",
                TimeOutConnection="10", EnableBreakingConnection="False", CountAttemptConnection="1")
    return archive(descriptor(dict(node=[node], OPCDANotActiveTags="False", OPCUANotClients="False",
                                   CreateLogFile="True", LogTrace="True")))


def groups(device):
    # Independently project the spans from the serialized one-word and two-word
    # markers. A real run must still check the driver's wire order.
    limit = int(device["MaxCountHoldingsRegisters"])
    gap = int(device["MaxCountBreakInRegisters"])
    tags = device["tag"]
    spans = []
    for tag in tags if isinstance(tags, list) else [tags]:
        start = int(tag["Address"])
        end = start + {"uint16": 1, "uint32": 2}[tag["TypeInDevice"]]
        if spans and start - spans[-1][1] <= gap and end - spans[-1][0] <= limit:
            spans[-1] = spans[-1][0], end
        else:
            spans.append((start, end))
    return tuple((a, b - a) for a, b in spans)


class MidnightProfile(unittest.TestCase):
    def setUp(self):
        self.source = fixture()
        self.enterContext(patch.object(lab, "SOURCE", hashlib.sha256(self.source).hexdigest()))

    def test_two_native_siblings_and_exact_model_spans(self):
        for size in (32, 62):
            with self.subTest(size=size):
                data = twin.build(self.source, size)
                self.assertEqual(twin.verify(data, size, self.source), hashlib.sha256(data).hexdigest())
                with ZipFile(BytesIO(data)) as z:
                    self.assertEqual(z.namelist(), [f"Twin{size}.mbc", "file1"])
                    self.assertEqual(z.read("file1"), b"fixture")
                    raw = z.read(z.namelist()[0])
                self.assertNotIn(b"[", raw)
                self.assertEqual(raw.count(b'"node":'), 2)
                self.assertEqual(raw.count(b'"tag":'), size)
                a, b = lab.parse(raw)["node"]
                self.assertEqual(groups(a["device"]), ((2840, 1),) if size == 32 else GROUPS)
                self.assertEqual(groups(b["device"]), GROUPS)
                for node, name, port in ((a, "A", "46170"), (b, "B", "46171")):
                    self.assertEqual(node["NameInTree"], name)
                    for p in ("", "R1", "R2", "R3"):
                        self.assertEqual(node[p + "IPPort"], port)
                        self.assertEqual(node[p + "IPAddress"], "127.0.0.1")
                    device = node["device"]
                    self.assertEqual((device["StartNow"], device["ReadingInterval"],
                                      device["BReadingInterval"], device["AnswerTimeOut"],
                                      device["RepeatConnection"], device["ReinitNode"]),
                                     ("True", "1000", "0", "5000", "10", "True"))

    def test_arbitrary_sources_and_unknown_sizes_refused(self):
        for source, size in ((self.source + b"x", 32), (self.source, 31), (self.source, 32.0)):
            with self.assertRaises(ValueError):
                twin.build(source, size)

    def test_even_a_fixture_with_changed_timing_is_refused(self):
        with ZipFile(BytesIO(self.source)) as z:
            root = lab.parse(z.read(z.namelist()[0]))
        node = root["node"]
        for record, key, value in ((root, "OPCDANotActiveTags", "True"),
                                   (root, "OPCUANotClients", "True"),
                                   (node, "EnableBreakingConnection", "True"),
                                   (node["device"], "BReadingInterval", "250"),
                                   (node["device"], "TReadingInterval", "s"),
                                   (node["device"], "ReadingInterval", "10")):
            with self.subTest(key=key), patch.dict(record, {key: value}):
                source = archive(lab.encode(root).encode("cp1251"))
                with patch.object(lab, "SOURCE", hashlib.sha256(source).hexdigest()):
                    with self.assertRaises(ValueError):
                        twin.build(source, 32)

    def test_mutation_of_either_node_or_companion_refused(self):
        data = twin.build(self.source, 32)
        with ZipFile(BytesIO(data)) as z:
            root = lab.parse(z.read("Twin32.mbc"))
        def repack(companion=b"fixture"):
            out = BytesIO()
            with ZipFile(BytesIO(data)) as src, ZipFile(out, "w") as dst:
                dst.writestr(src.infolist()[0], lab.encode(root).encode("cp1251"))
                dst.writestr(src.infolist()[1], companion)
            return out.getvalue()

        self.assertEqual(repack(), data)
        with self.assertRaises(ValueError):
            twin.verify(repack(b"changed"), 32, self.source)
        a, b = root["node"]
        for record, key, value in ((a, "IPPort", "50007"), (b, "IPAddress", "192.0.2.1"),
                                   (b, "R3ChannelEnable", "True"), (a, "EnableScript", "True"),
                                   (a["device"]["tag"], "Access", "ReadWrite"),
                                   (b["device"]["tag"][-1], "IsWriteRegister", "True"),
                                   (b, "IPPort", a["IPPort"]), (root, "MQTTConnect", "True")):
            with self.subTest(key=key), patch.dict(record, {key: value}):
                with self.assertRaises(ValueError):
                    twin.verify(repack(), 32, self.source)
        with self.assertRaises(ValueError):
            twin.verify(data, 62, self.source)

    def test_output_is_exclusive(self):
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            path = Path(tmp) / "new"
            twin.generate(self.source, path)
            self.assertEqual(sorted(p.name for p in path.iterdir()), ["Twin32.mbp", "Twin62.mbp"])
            for size in (32, 62):
                self.assertEqual((path / f"Twin{size}.mbp").read_bytes(), twin.build(self.source, size))
            with self.assertRaises(FileExistsError):
                twin.generate(self.source, path)


if __name__ == "__main__":
    unittest.main()

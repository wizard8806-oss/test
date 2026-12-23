"""No user archive, OPC activation or sockets needed for these checks."""
from collections import Counter
from io import BytesIO
import json
import unittest
from zipfile import ZipFile

from build_oshsky_bench_opc import STEM, check, descriptor
from review_masteropc_process_tags_01 import preserve_members


def synthetic():
    device = dict(NameInTree="Device1", SourceCodeScript="old", tag=dict(
        NameInTree="MapVersion", Access="ReadWrite", SourceCodeWrite="old"))
    node = dict(NameInTree="codex", device=device, IPPort="50008", SourceCodeScript="old",
                R1ChannelEnable="True", R1IPPort="50008", R1IPAddress="unused")
    return descriptor(dict(node=[dict(NameInTree="OTHER"), node], MQTT_USERNAME="unused"))


def archive(body):
    buf = BytesIO()
    with ZipFile(buf, "w") as out:
        out.writestr(STEM + ".mbc", body)
        out.writestr("file1", b"fixture")
    return buf.getvalue()


class BenchProfile(unittest.TestCase):
    def test_only_stand(self):
        body = synthetic()
        check(archive(body))
        for marker in (b"unused", b"old", b"OTHER", b"codex", b"50008", b"ReadWrite"):
            self.assertNotIn(b'"' + marker + b'"', body)
        bus = json.loads(body, object_pairs_hook=preserve_members)["node"]
        self.assertEqual((bus["NameInTree"], bus["IPAddress"], bus["IPPort"]),
                         ("STEND_50007", "127.0.0.1", "50007"))
        self.assertEqual(bus["R1ChannelEnable"], "False")

    def test_repeated_members_and_counter_order(self):
        device = json.loads(synthetic(), object_pairs_hook=preserve_members)["node"]["device"]
        tags = device["tag"]
        self.assertEqual(len({t["NameInTree"] for t in tags}), 117)
        self.assertEqual(Counter(t["Access"] for t in tags), {"ReadOnly": 117})
        self.assertEqual(Counter(t["Type"] for t in tags), {"uint16": 113, "uint32": 4})
        for t in tags:
            if t["Type"] == "uint32":
                self.assertEqual(t["UBSDevice"], "False")
                for minutes in (12, 12842, 65535, 65536, 65537, 0x12345678, 0xffffffff):
                    raw = (minutes & 65535).to_bytes(2, "big") + (minutes >> 16).to_bytes(2, "big")
                    ordered = bytes(raw[int(i)] for i in t["StringChangeBytes"][:4])
                    self.assertEqual(int.from_bytes(ordered, "little"), minutes)

    def test_reject_changes(self):
        body = synthetic()
        for key, before, after in (("IPPort", "50007", "50008"),
                                   ("IPAddress", "127.0.0.1", "127.0.0.2"),
                                   ("NameInTree", "STEND_50007", "codex"),
                                   ("NameInTree", "MapVersion", "OtherVersion"),
                                   ("Access", "ReadOnly", "ReadWrite"),
                                   ("R1ChannelEnable", "False", "True"),
                                   ("StartNow", "False", "True"),
                                   ("MQTTConnect", "False", "True"),
                                   ("UBSDevice", "False", "True"),
                                   ("EnableProgramBeforeTagWrite", "False", "True")):
            token = f'"{key}":\t"{before}"'.encode()
            self.assertIn(token, body)
            changed = body.replace(token, f'"{key}":\t"{after}"'.encode(), 1)
            with self.subTest(key=key, value=after), self.assertRaises(ValueError):
                check(archive(changed))


if __name__ == "__main__":
    unittest.main()

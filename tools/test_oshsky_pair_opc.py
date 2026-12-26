import json
import unittest

from build_oshsky_bench_opc import encode, plan
from prepare_oshsky_pair_opc import validate
from review_masteropc_process_tags_01 import preserve_members
from test_oshsky_bench_opc import archive, synthetic


def profile(change=None, codec="cp1251"):
    nodes = []
    for name, port in [("codex", "50008"), ("Стенд", "50007")]:
        node = json.loads(synthetic(), object_pairs_hook=preserve_members)["node"]
        node.update(NameInTree=name, IPPort=port)
        for tag, row in zip(node["device"]["tag"], plan()["tags"], strict=True):
            tag["Type"] = "uint32"
            tag["Access"] = row["source_access"]
        nodes.append(node)
    if change:
        change(nodes)
    return archive(encode(dict(node=nodes)).encode(codec))


class Verification(unittest.TestCase):
    def test_both_encodings(self):
        for encoding in ("cp1251", "utf-8-sig"):
            self.assertEqual(validate(profile(codec=encoding)), 117)

    def test_isolation(self):
        for change in [
            lambda n: n.pop(),
            lambda n: n.append(n[1]),
            lambda n: n[1].update(IPPort="50008"),
            lambda n: n[0].update(IPPort="50007"),
            lambda n: n[1].update(UseReservedChannels="True"),
            lambda n: n[1].update(NameInTree="STEND_50007"),
        ]:
            with self.assertRaises(ValueError):
                validate(profile(change))

    def test_map(self):
        for key, change in [
            ("Pump4RunMinutes", dict(UBSDevice="True")),
            ("RemotePrepare", dict(Access="ReadOnly")),
            ("RemoteConfirm", dict(Address="3640")),
            ("PressureSP_Command", dict(IsWriteRegister="True")),
            ("Vfd2FreqRaw", dict(EnableProgramAfterTagRead="True")),
        ]:

            def edit(nodes):
                (tag,) = [r for r in nodes[1]["device"]["tag"] if r["NameInTree"] == key]
                tag.update(change)

            with self.assertRaisesRegex(ValueError, key):
                validate(profile(edit))


if __name__ == "__main__":
    unittest.main()

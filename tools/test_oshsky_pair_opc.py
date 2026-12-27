import json
import unittest
from io import BytesIO
from zipfile import ZipFile

from build_oshsky_bench_opc import encode, plan
from prepare_oshsky_pair_opc import FREQUENCIES, pair_profile
from prepare_oshsky_pair_opc import MANUAL, VERSION_TAGS, descriptor, manual_profile, read_nodes, validate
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

    def test_private_profile(self):
        for encoding in ("cp1251", "utf-8", "utf-8-sig"):
            initial = profile(codec=encoding)
            new = manual_profile(initial)
            self.assertEqual(validate(new, manual=True), 119)
            self.assertEqual(validate(initial), 117)
            self.assertEqual(descriptor(new)[2], encoding)
            with ZipFile(BytesIO(initial)) as left, ZipFile(BytesIO(new)) as right:
                self.assertEqual(left.read("file1"), right.read("file1"))
            production, bench = read_nodes(initial)
            saved, updated = read_nodes(new)
            self.assertEqual(production, saved)
            self.assertEqual(
                descriptor(initial)[1].split('"Стенд"')[0], descriptor(new)[1].split('"Стенд"')[0]
            )
            for a, b in zip(bench["device"]["tag"], updated["device"]["tag"][:117], strict=True):
                if a["NameInTree"] in MANUAL:
                    self.assertEqual(a["Access"], "ReadOnly")
                    self.assertEqual(b, dict(a, Access="ReadWrite", ReadAfterWrite="True"))
                else:
                    self.assertEqual(a, b)
            extra = updated["device"]["tag"][117:]
            self.assertEqual({t["NameInTree"]: int(t["Address"]) for t in extra}, VERSION_TAGS)
            self.assertEqual({t["Access"] for t in extra}, {"ReadOnly"})
            with self.assertRaises(ValueError):
                manual_profile(new)

    def test_pair_control_preserves_read_timing_and_other_routes(self):
        def timing(nodes):
            for node in nodes:
                node["device"].update(RepeatConnection="10", RepeatCountForWrite="3", AnswerTimeOut="5000")
                for tag in node["device"]["tag"]:
                    if tag["NameInTree"] in FREQUENCIES:
                        tag["ResetCommand"] = "False"
            nodes.insert(0, dict(NameInTree="Independent", device=nodes[0]["device"]))

        for codec in ("cp1251", "utf-8", "utf-8-sig"):
            start = profile(timing, codec)
            result = pair_profile(start)
            self.assertEqual(validate(result, pair=True), 119)
            self.assertEqual(descriptor(result)[2], codec)
            with ZipFile(BytesIO(start)) as a, ZipFile(BytesIO(result)) as b:
                self.assertEqual(a.read("file1"), b.read("file1"))
            original = read_nodes(start)
            after = read_nodes(result)
            self.assertEqual(after[0], original[0])
            for old, new in zip(original[1:], after[1:], strict=True):
                device = old["device"]
                tags = device["tag"]
                device["RepeatCountForWrite"] = "0"
                for t in tags:
                    if t["NameInTree"] in FREQUENCIES:
                        t.update(Access="ReadWrite", ReadAfterWrite="True", ResetCommand="True")
                seed = next(t for t in tags if t["NameInTree"] == "PlcSchemaVersion")
                tags.extend(dict(seed, NameInTree=k, Address=str(v)) for k, v in VERSION_TAGS.items())
                self.assertEqual(new, old)
                self.assertEqual(sum(t["Access"] == "ReadWrite" for t in tags), 10)
            with self.assertRaises(ValueError):
                pair_profile(result)

    def test_bad_command_policy_or_wrong_register(self):
        for bad in (dict(IsWriteRegister="True"), dict(Address="2180"), dict(Type="uint16")):
            with self.assertRaises(ValueError):
                pair_profile(profile(lambda nodes: next(
                    t for t in nodes[0]["device"]["tag"] if t["NameInTree"] == "FollowersFrequencyRaw"
                ).update(bad)))
        for bad in (dict(RepeatCountForWrite="21"), dict(ResetCommands="False")):
            with self.assertRaises(ValueError):
                pair_profile(profile(lambda nodes: nodes[1]["device"].update(bad)))

    def test_multiple_nodes_in_starting_profile(self):
        # MasterOPC repeats the JSON "node" member for each of the six channels.
        def add_channels(nodes):
            other = [dict(NameInTree=f"Station{i}", device=nodes[0]["device"]) for i in range(4)]
            nodes[:] = [*other[:2], nodes[0], other[2], nodes[1], other[3]]

        initial = profile(add_channels)
        updated = manual_profile(initial)
        old = read_nodes(initial)
        new = read_nodes(updated)
        self.assertEqual(len(new), 6)
        self.assertEqual(
            [n for n in old if n["NameInTree"] != "Стенд"], [n for n in new if n["NameInTree"] != "Стенд"]
        )
        self.assertEqual(len(old[4]["device"]["tag"]), 117)
        self.assertEqual(len(new[4]["device"]["tag"]), 119)
        self.assertEqual(validate(updated, manual=True), 119)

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
            ("Pump3ManualFrequencyViewRaw", dict(Address="2180")),
            ("Pump1ManualFrequencyViewRaw", dict(Access="ReadWrite")),
            ("Pump2ManualFrequencyViewRaw", dict(IsWriteRegister="True")),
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

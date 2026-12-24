from io import BytesIO
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED

from _runtime import SCADA_SEED
from check_oshsky_runtime_types import Layout, inspect
import prepare_oshsky_office as kit
from prepare_oshsky_trends import MAIN, Trends
from test_oshsky_trends import fixture, variables, text


def archive_variables(extra=()):
    seed = (SCADA_SEED/"Variables.svr").read_bytes()
    ref = next(v for v in Layout(seed).run().records if v["external"] and v["type"] == 7)
    tail = seed[ref["address_position"]+4+len(ref["address"].encode("utf-16le")):ref["end"]]
    data = bytearray(variables())
    struct.pack_into("<qI", data, 0, 105+len(extra), 2)
    data.extend(text("External") + struct.pack("<BII", 0, 1234, 4+len(extra)))
    for i, name in enumerate((*kit.PUMPS, *extra)):
        address = "codex.Device1."+name
        data.extend(text(name)+struct.pack("<qII", 101+i, 2000+4*i, len(address))
                    +address.encode("utf-16le")+tail)
    return bytes(data)+bytes(4)


def profile(encoding="cp1251", change=None, rotation=None):
    body = ['"Category":"Device"', '"NameInTree":"Device1"', '"StringChangeBytesINT32":"32107654"']
    labels = [*kit.PUMPS, "PressureSP_Command", "RemotePrepare", "RemoteConfirm",
              "ResetScadaPrepare", "ResetScadaConfirm"] + [f"Other{i}" for i in range(108)]
    for i, name in enumerate(labels):
        obj = dict(Category="Teg", NameInTree=name, Address=str(2200+2*i),
                   Region="HOLDING_REGISTERS", Type="uint32", TypeInDevice="uint32",
                   Access="ReadWrite" if 4<=i<9 else "ReadOnly", TegCalculation="False",
                   UBSDevice="True", StringChangeBytes="10325476", Comment="Насосы")
        if i == 2 and change:
            obj.update(change)
        if rotation and 9 <= i < 9 + len(rotation):
            label, number = list(rotation.items())[i-9]
            obj.update(NameInTree=label, Address=str(number), TypeInDevice="uint16",
                       Enabled="True", StringChangeBytes="10325476")
        body.append('"tag":\t'+json.dumps(obj, ensure_ascii=False))
    source = ('{"node":{"NameInTree":"other","UBSDevice":"True"},'
              '"node":{"Category":"Bus","NameInTree":"codex","device":{'+',\r\n'.join(body)+'}}}')
    data = BytesIO()
    with ZipFile(data, "w", ZIP_DEFLATED) as z:
        z.writestr(Path(kit.PROFILE).with_suffix(".mbc").name, source.encode(encoding))
        z.writestr("file1", b"unchanged")
    return data.getvalue()


class Office(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.src = self.root/"Projects"/"demo"
        self.src.mkdir(parents=True)
        self.svr = self.src/"Variables.svr"
        self.svr.write_bytes(archive_variables())
        self.trend = self.src/"Trends.str"
        self.trend.write_bytes(fixture())
        self.mbp = self.root/"SERVERCFG"/kit.PROFILE
        self.mbp.parent.mkdir()
        self.mbp.write_bytes(profile())

    def test_staged_pair_and_exact_delta(self):
        inputs = [self.svr,self.trend,self.mbp]
        old = [p.read_bytes() for p in inputs]
        folder = self.root/"private"
        with patch.object(kit,"SOURCE",kit.sha(old[2])):
            kit.build(self.src,self.mbp,folder)
            kit.build(self.src,self.mbp,self.root/"second",folder/"Trends.str")
        self.assertEqual(old, [p.read_bytes() for p in inputs])
        self.assertEqual({kit.PROFILE,"Trends.str","CHECKED.txt"},{p.name for p in folder.iterdir()})
        chart = Trends((folder/"Trends.str").read_bytes()).run()
        self.assertEqual([c.variable for c in chart.groups[MAIN].rows],list(range(10,16)))
        edited = folder/kit.PROFILE
        self.assertTrue(all(ok for _,ok in inspect(edited,self.svr)))
        with ZipFile(self.mbp) as before, ZipFile(edited) as after:
            self.assertEqual(before.namelist(),after.namelist())
            self.assertEqual(before.read("file1"),after.read("file1"))
            name = before.namelist()[0]
            descriptor = before.read(name)
            # First inheritance flag is outside the pump device, last 113 are untouched.
            marker = b'"UBSDevice": "True"'
            self.assertEqual(descriptor.count(marker),117)
            self.assertEqual(after.read(name), descriptor.replace(marker,b'"UBSDevice": "False"',4))

    def test_several_encodings(self):
        for encoding in ("utf-8-sig","utf-8","cp1251"):
            data = profile(encoding)
            with patch.object(kit, "SOURCE", kit.sha(data)):
                out = kit.corrected_mbp(data, self.svr)
            self.assertTrue(all(ok for _,ok in inspect(BytesIO(out),self.svr)))

    def test_reject_unverified_profile_and_inconsistent_input(self):
        for kv in (dict(Access="ReadWrite"),dict(UBSDevice="False"),dict(Type="uint16"),
                   dict(StringChangeBytes="32107654"),dict(Address="2200"),dict(NameInTree=kit.PUMPS[0])):
            data = profile(change=kv)
            with patch.object(kit, "SOURCE", kit.sha(data)),self.assertRaises(ValueError):
                kit.corrected_mbp(data,self.svr)
        with self.assertRaises(ValueError):
            kit.build(self.src,self.mbp,self.root/"new")
        self.assertFalse((self.root/"new").exists())
        with patch.object(kit,"SOURCE",kit.sha(self.mbp.read_bytes())):
            for dest in (self.src/"new",self.src.parent/"new",self.mbp.parent/"new",self.root):
                with self.assertRaises(ValueError):
                    kit.build(self.src,self.mbp,dest)
            with self.assertRaises(ValueError):
                kit.build(self.src,self.mbp,self.root/"new",self.trend)
            self.assertFalse((self.root/"new").exists())


if __name__=="__main__":
    unittest.main()

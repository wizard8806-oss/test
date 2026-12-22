import json
from pathlib import Path
import struct
import tempfile
import unittest
from zipfile import ZipFile

from _runtime import SCADA_SEED
from check_oshsky_runtime_types import inspect, Layout


def string(text, wide=False):
    return struct.pack("<I", len(text)) + text.encode("utf-16le" if wide else "utf8")


class Types(unittest.TestCase):
    def check(self, types=(7,7,7,7), opc_type="uint32", duplicate=False):
        with tempfile.TemporaryDirectory() as d:
            mbp, svr = Path(d)/"test.mbp", Path(d)/"Variables.svr"
            seed = (SCADA_SEED/"Variables.svr").read_bytes()
            var = next(v for v in Layout(seed).run().records if v["external"] and v["type"] == 7)
            tags, records = [], []
            for i, typ in enumerate(types):
                name = f"Pump{i+1}RunMinutes"
                item = "codex.Device1." + name
                tags.append('"tag":'+json.dumps(dict(NameInTree=name, Category="Teg", Address=str(2200+2*i),
                            Region="HOLDING_REGISTERS", TypeInDevice="uint32", Type=opc_type,
                            TegCalculation="False", UBSDevice="True", StringChangeBytes="10325476")))
                tail = var["address_position"] + len(string(var["address"], True)) + 6
                records.append(string(name) + struct.pack("<qI",71+i,4*i) + string(item,True)
                               + struct.pack("<bIB",-1,typ,1) + seed[tail:var["end"]])
            if duplicate:
                tags.append(tags[0])
            device = '{"Category":"Device","NameInTree":"Device1","StringChangeBytesINT32":"32107654",'
            body = '{"Category":"Bus","NameInTree":"codex","dev":'+device+','.join(tags)+'}}'
            with ZipFile(mbp, "w") as archive:
                archive.writestr("test.mbc",body)
            svr.write_bytes(struct.pack("<qI",75,1)+string("pump")+struct.pack("<BII",0,1,len(records))
                            + b"".join(records)+bytes(4))
            original = (mbp.read_bytes(),svr.read_bytes())
            rows = list(inspect(mbp,svr))
            self.assertEqual(original,(mbp.read_bytes(),svr.read_bytes()))
            return rows

    def test_types_and_order_are_distinct(self):
        rows = self.check()
        self.assertEqual(len(rows), 8)
        self.assertTrue(all(ok for _,ok in rows))
        self.assertIn("32107654",rows[1][0])
        self.assertIn("10325476",rows[1][0])

    def test_mismatched_scada(self):
        self.assertEqual([ok for _,ok in self.check(types=(7,7,6,7))[::2]], [True,True,False,True])

    def test_mismatched_server(self):
        self.assertFalse(any(ok for _,ok in self.check(opc_type="int32")[::2]))

    def test_duplicate_tag(self):
        self.assertFalse(self.check(duplicate=True)[0][1])

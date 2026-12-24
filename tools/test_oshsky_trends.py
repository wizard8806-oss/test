"""Synthetic layout, cross-checked against all 25 reviewed native offsets."""
from pathlib import Path
import struct
import tempfile
import unittest

from _runtime import SCADA_SEED
from prepare_oshsky_trends import Layout, MAIN, SOURCES, TITLE, Trends, prepare, stage


def text(s):
    return struct.pack("<I", len(s.encode())) + s.encode()


def variables():
    seed = (SCADA_SEED/"Variables.svr").read_bytes()
    item = next(v for v in Layout(seed).run().records if not v["external"] and v["type"] == 8)
    tail = seed[item["body"]+4:item["end"]]
    items = [text(name) + struct.pack("<qI", i+10, 9000+4*i) + tail
             for i, name in enumerate((*SOURCES, *(f"TrendVfd{n}CurrentA" for n in range(1, 5))))]
    return (struct.pack("<qI", 20, 1) + text("Demo") + struct.pack("<BII", 0, 1, len(items))
            + b"".join(items) + bytes(4))


def fixture():
    data = bytearray((SCADA_SEED/"Trends.str").read_bytes())
    struct.pack_into("<qI", data, 0, 14, 12)
    struct.pack_into("<I", data, 57, 12)
    uid = struct.unpack_from("<I", data, 99)[0]
    series = 0

    def group(ident, name, title, rows):
        nonlocal uid, series
        uid += 4
        data.extend(struct.pack("<I", ident) + text(name) + text(title) + struct.pack("<BII", 0, uid, len(rows)))
        for pos, (label, desc, var, rgb) in enumerate(rows, 1):
            uid += 4
            series += 1
            data.extend(struct.pack("<q", series) + text(label) + bytes(4) + text(desc))
            body = bytearray(82)
            struct.pack_into("<4f", body, 0, 787, 72+50*pos, 1251, 40)
            struct.pack_into("<BI", body, 36, 255, rgb)
            struct.pack_into("<qIBBddBB", body, 50, var, uid, pos, 0, 0., 100., 1, 0)
            data.extend(body)

    group(1, MAIN, TITLE, [("Trend1", "Фактическое давление", 10, 0x00FFFF),
                           ("Trend2", "Уставка ПЛК", 11, 0x00FF00),
                           ("Trend3", "Частота ПЧ 1", 12, 0xFFFFFF)])
    for i, (name, label) in enumerate((("TrendGroup3", "Частота RAW · Гц = RAW/10"),
                                       (MAIN + "_current", "Ток RAW · А = RAW/10"))):
        group(2+i, name, label, [(f"Trend{i+4}", label, 12+4*i, 0xFFFFFF)])
    for n in range(1, 5):
        for i, (kind, title) in enumerate((("F", "Частота, Гц"), ("I", "Ток, А"))):
            label = f"{title} · насос {n}"
            group(2+2*n+i, f"R4Trend{kind}{n}", label,
                  [(f"R4Series{kind}{n}", label, 11+n+4*i, 0xFFFFFF)])
    return bytes(data)


class NightTrends(unittest.TestCase):
    def setUp(self):
        self.old, self.svr = fixture(), variables()

    def test_reviewed_layout(self):
        offsets = (99, 189, 320, 449, 578, 661, 788, 877, 994, 1076, 1208, 1280, 1402,
                   1484, 1616, 1688, 1810, 1892, 2024, 2096, 2218, 2300, 2432, 2504, 2626)
        first = struct.unpack_from("<I", self.old, 99)[0]
        self.assertEqual([struct.unpack_from("<I", self.old, pos)[0] for pos in offsets],
                         [first+4*j for j in range(25)])

    def test_preserve_old_groups_and_exact_mapping(self):
        buf = prepare(self.old, self.svr)
        before, after = (Trends(b).run() for b in (self.old, buf))
        self.assertEqual(list(before.groups), list(after.groups))
        for key, g in before.groups.items():
            saved = after.groups[key]
            self.assertEqual((saved.ident, saved.title, saved.editable), (g.ident, g.title, g.editable))
            self.assertEqual(g.rows, saved.rows[:len(g.rows)])
            if key != MAIN:
                self.assertEqual(g.rows, saved.rows)
        curves = after.groups[MAIN].rows
        self.assertEqual([r.variable for r in curves], list(range(10, 16)))
        self.assertEqual([r.caption for r in curves[2:]], [f"Частота ПЧ {i}" for i in range(1, 5)])
        self.assertEqual(len({r.color for r in curves}), 6)
        self.assertEqual([r.body[62] for r in curves], list(range(1, 7)))
        self.assertEqual(len(after.uids), 28)
        self.assertEqual(after.next_id, 17)
        for r in curves[3:]:
            self.assertEqual(r.body[63:], curves[2].body[63:])

    def test_unexpected_inputs(self):
        bad = bytearray(self.old)
        struct.pack_into("<q", bad, 1616-8, 16)  # F2 points to a current
        for b in [bad, self.old[:-1], self.old + b"x", self.old.replace(b"R4TrendF4", b"R4TrendF1"),
                  self.old.replace(b"Trend3", b"Trend1"), prepare(self.old, self.svr)]:
            with self.assertRaises(ValueError):
                prepare(b, self.svr)
        for b in [self.svr.replace(b"TrendVfd4FreqHz", b"TrendVfd3FreqHz"),
                  self.svr.replace(b"TrendVfd3FreqHz", b"TrendVfd3RawHz_")]:
            with self.assertRaises(ValueError):
                prepare(self.old, b)

    def test_stage_only_outside_projects(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root/"Projects"/"demo"
            project.mkdir(parents=True)
            (project/"Variables.svr").write_bytes(self.svr)
            (project/"Trends.str").write_bytes(self.old)
            output = root/"private"
            stage(project, output)
            self.assertEqual([p.name for p in output.iterdir()], ["Trends.str"])
            self.assertEqual((output/"Trends.str").read_bytes(), prepare(self.old, self.svr))
            for p in [project/"scratch", project.parent/"scratch", output, root]:
                with self.assertRaises(ValueError):
                    stage(project, p)
            self.assertEqual((project/"Trends.str").read_bytes(), self.old)
            self.assertEqual((project/"Variables.svr").read_bytes(), self.svr)


if __name__ == "__main__":
    unittest.main()

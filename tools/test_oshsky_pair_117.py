"""The two missing optional markers must never change any actual drive binding."""

from pathlib import Path
import struct
import tempfile
import unittest

from prepare_oshsky_pair_117 import match_profile, stage, STAND, FIELD, UNAVAILABLE, Layout, read_nodes
from test_oshsky_pair_opc import profile, manual_profile
from test_oshsky_pair_scada import example_files, native_vars, pair, prepare, fixture


def inputs():
    cfg = profile()
    base = native_vars()
    field = read_nodes(cfg)[0]["device"]["tag"]
    first = next(v for v in Layout(base).run().records if v["address"] == FIELD + "MapVersion")
    extra = [r["NameInTree"] for r in field if r["NameInTree"] not in pair.ITEMS]
    tail = base[first["address_position"] + len(pair.string(first["address"], True)) : first["end"]]
    more = b"".join(
        pair.string("Old" + key)
        + struct.pack("<qI", 100 + i, 20000 + 4 * i)
        + pair.string(FIELD + key, True)
        + tail
        for i, key in enumerate(extra)
    )
    old = (
        pair.I64(200)
        + base[8 : first["start"] - 4]
        + pair.U32(117)
        + base[first["start"] : -4]
        + more
        + bytes(4)
    )
    variables = pair.variables(old)
    scripts, _ = pair.scripts(example_files()["Scripts/Scripts.ssc"])
    return variables, cfg, scripts, pair.trends(prepare(fixture(), old), variables)


class Match117(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = inputs()

    def test_current_profile(self):
        changed = match_profile(*self.data)
        before = Layout(self.data[0]).run().records
        after = Layout(changed).run().records
        self.assertEqual(len(after), len(before) - 2)
        self.assertEqual(changed[:8], self.data[0][:8])
        self.assertEqual(
            {
                row["id"]: self.data[0][row["start"] : row["end"]]
                for row in before
                if row["address"] not in UNAVAILABLE
            },
            {row["id"]: changed[row["start"] : row["end"]] for row in after},
        )
        items = {row["address"] for row in after if row["external"]}
        self.assertEqual(sum(address.startswith(FIELD) for address in items), 117)
        self.assertEqual(sum(address.startswith(STAND) for address in items), 42)
        self.assertEqual(items & UNAVAILABLE, set())
        self.assertTrue(all(STAND + f"Pump{i}ManualFrequencyViewRaw" in items for i in range(1, 5)))
        self.assertEqual(pair.draft_ids(changed), pair.draft_ids(self.data[0]))

    def test_mismatched_inputs(self):
        raw, cfg, scr, graph = self.data
        for wrong in [
            raw[:-1],
            match_profile(*self.data),
            raw.replace(
                (STAND + "PressureSP_x100").encode("utf-16le"),
                (STAND + "PressureSP_x101").encode("utf-16le"),
            ),
        ]:
            with self.assertRaises((AssertionError, ValueError)):
                match_profile(wrong, cfg, scr, graph)
        with self.assertRaises(ValueError):
            match_profile(raw, manual_profile(cfg), scr, graph)
        with self.assertRaises(ValueError):
            match_profile(
                raw,
                cfg,
                scr.replace("Outputs<>27110".encode("utf-16le"), "Outputs<>27111".encode("utf-16le")),
                graph,
            )

    def test_private_output(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            project = root / "Projects" / "Kut-Stand"
            (project / "Scripts").mkdir(parents=True)
            cfg = root / "baseline.mbp"
            paths = [project / "Variables.svr", cfg, project / "Scripts/Scripts.ssc", project / "Trends.str"]
            for path, raw in zip(paths, self.data, strict=True):
                path.write_bytes(raw)
            output = root / "private"
            stage(project, cfg, output)
            self.assertEqual(list(output.iterdir()), [output / "Variables.svr"])
            self.assertEqual((output / "Variables.svr").read_bytes(), match_profile(*self.data))
            for target in [project / "private", project.parent / "other", output]:
                with self.assertRaises(ValueError):
                    stage(project, cfg, target)
            self.assertEqual(tuple(p.read_bytes() for p in paths), self.data)

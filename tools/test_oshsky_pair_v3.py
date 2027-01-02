"""No service, office project or PLC. Native 2.6.15 records plus simulated telemetry."""

import subprocess
import tempfile
import unittest
from pathlib import Path

import oshsky_pair_v3_scripts as sc
import prepare_oshsky_pair_scada as pair
import prepare_oshsky_pair_v3 as v
from _runtime import ROOT, fpc, fpc_units
from prepare_oshsky_pair_117 import match_profile
from test_oshsky_pair_opc import profile
from test_oshsky_pair_scada import example_files, native_vars

SP_SRC = ROOT / "artifacts/station-setpoint-click-fix-01/scripts/StationDiagnostics.txt"


def example():
    old = example_files()
    mbp = profile()
    raw = native_vars()
    ref = [r for r in v.Layout(raw).run().records if r["external"]]
    names = {r["address"] for r in ref}
    additional = [
        v.KUT + t["NameInTree"]
        for t in v.read_nodes(mbp)[0]["device"]["tag"]
        if v.KUT + t["NameInTree"] not in names
    ]
    record = ref[0]
    pos = record["address_position"] + len(pair.string(record["address"], True))
    at = record["start"] - 4
    src = (
        pair.I64(200)
        + raw[8:at]
        + pair.U32(117)
        + raw[at + 4 : -4]
        + b"".join(
            pair.string("Test" + str(i))
            + pair.I64(i + 100)
            + pair.U32(i * 4 + 50000)
            + pair.string(tag, True)
            + raw[pos : record["end"]]
            for i, tag in enumerate(additional)
        )
        + bytes(4)
    )
    initial = pair.variables(src)
    trends = pair.trends(old[v.TRENDS], initial)
    converted, events = pair.scripts(old[v.SCRIPT])
    here = SP_SRC.read_text(encoding="utf-8-sig").split("\nimplementation\n")[1]
    draft = (
        "procedure StationSpAdjust("
        + here.split("procedure StationSpAdjust(")[1].split("procedure StationSpCancel(")[0]
    )
    before = next(r[3] for r in pair.parse_scripts(converted) if r[1] == "StationDiagnostics")
    after = before[:-1] + draft.splitlines() + ["end."]
    converted = converted.replace(pair.pack(before), pair.pack(after))
    data = match_profile(initial, mbp, converted, trends)
    b = v.Builder({"stations": []})

    def page(key, ident):
        rows = [b.text(key + "Top", "Текст", (0, 64, 500, 40))]
        if key == "PageUiCharts":
            rows.append(b"\x0a\x00" + pair.string("TrendViewer1") + bytes(302))
        return b.page(key, "Выбор", ident, rows)

    base = old[v.PAGES_FILE]
    base = base[:8] + pair.U32(6) + base[12:] + page("PageUiCharts", 4) + page("PageUiAlarms", 5)
    pages = pair.pages(base, events, pair.draft_ids(initial))
    groups = pair.U32(6) + b"".join(
        pair.U32(i) + pair.string("Группа " + str(i)) + pair.U32(76 if i else 75) + bytes(4) for i in range(6)
    )
    files = dict.fromkeys((*v.SOURCES_ONLY, "Archive.sar"), b"fixed")
    files.update({v.PAGES_FILE: pages, v.SCRIPT: converted, v.SVR: data, v.TRENDS: trends, v.GROUPS: groups})
    return files, mbp


class Native(unittest.TestCase):
    def test_sources(self):
        files, mbp = example()
        built = v.transform(files, mbp)
        for name in files:
            self.assertEqual(files[name] != built[name], name in (v.SCRIPT, v.SVR, v.GROUPS, v.PAGES_FILE))
        before = v.message_groups(files[v.GROUPS])
        after = v.message_groups(built[v.GROUPS])
        self.assertEqual([after[i] for i in before], list(before.values()))
        self.assertEqual(len(after), 8)
        checked = v.Layout(built[v.SVR]).run().records
        external = [r["address"] for r in checked if r["external"]]
        self.assertEqual(len(external), 198)
        self.assertEqual(len(set(external)), len(external))
        # Both OPC branches expose 119 tags. SCADA subscribes to a subset on the bench.
        for site, expected in ((v.KUT, 119), (v.PREFIX, 79)):
            self.assertEqual(sum(address.startswith(site) for address in external), expected)
            for tag in v.VERSION_TAGS:
                self.assertIn(site + tag, external)
            for n in range(1, 5):
                self.assertIn(site + f"Pump{n}AutoMember", external)
        for key, items in v.layout().items():
            _, _, objects = v.page_span(built[v.PAGES_FILE], key)
            self.assertTrue(all(t.name in objects for t in items))
        self.assertRaises(ValueError, v.transform, built, mbp)

    def test_runtime(self):
        self.assertIn("Pair native OK", self.run_pascal())

    def test_display_loss_and_recovery(self):
        self.assertIn("Pair display OK", self.run_pascal("oshsky-pair-display.pas.in"))

    def run_pascal(self, scenario=None):
        groups = {
            "TM_Text": [
                "BenchRemoteStatus",
                "RemoteStatus",
                "ProcessMainScope",
                "BenchSpNote",
                "ProcessSpDraft",
                "ProcessSpApply",
                "ProcessSpCancel",
                "RemoteConfirmButton",
                "BenchRemoteConfirmButton",
            ],
            "TM_Field": [],
            "TM_Variable": [],
        }
        for tiles in v.layout().values():
            for t in tiles:
                groups["TM_Field" if t.field else "TM_Text"].append(t.name)
                if t.field:
                    groups["TM_Variable"].append(t.name + "Buf")
        fixtures = ROOT / "tools/fixtures"
        code = (fixtures / "oshsky-pair-v3.pas.in").read_text("utf8")
        if scenario:
            # Keep the mock host, real procedure slot, Tick and Setup only.
            host, marker, _ = code.partition("procedure CheckStalledCounterDuringEdit;")
            self.assertTrue(marker)
            code = host + (fixtures / scenario).read_text("utf8")
        for k, part in {
            "GLOBALS": sc.GLOBALS,
            "CODE": sc.direct_draft(SP_SRC.read_text("utf-8-sig")) + "\n" + sc.procedures([6, 7]),
            "OBJECTS": "\n".join(f"  {key}:{kind};" for kind, names in groups.items() for key in names),
            "INIT": "\n".join(f"  {key}:={kind}.Create;" for kind, names in groups.items() for key in names),
        }.items():
            code = code.replace("@@" + k + "@@", part)
        # Simple-Editor accepts TimeToStr(Now) but not all of SysUtils.
        self.assertNotIn("formatdatetime(", code.lower())
        self.assertIn("TimeToStr(Now)", code)
        compiler = fpc()
        with tempfile.TemporaryDirectory() as path:
            src = Path(path) / "check.pas"
            src.write_text(code, encoding="utf8")
            run = subprocess.run(
                [
                    str(compiler),
                    "-Mdelphi",
                    "-Cr",
                    "-Co",
                    *["-Fu" + str(x) for x in fpc_units(compiler)],
                    str(src),
                ],
                check=False,
                cwd=path,
                capture_output=True,
                text=True,
            )
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            out = subprocess.run(
                [str(src.with_suffix(""))], check=False, cwd=path, capture_output=True, text=True
            )
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            return out.stdout

    def test_stage(self):
        files, mbp = example()
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            src = root / "Projects" / "Kut-Stand-Check"
            (src / "Scripts").mkdir(parents=True)
            for k, data in files.items():
                (src / k).write_bytes(data)
            profile_path = root / "fixture.mbp"
            profile_path.write_bytes(mbp)
            out = root / "Kut-Stand-V4"
            with self.assertRaises(ValueError):
                v.stage(src, profile_path, src.parent / out.name)
            bad = root / "bad"
            bad.symlink_to(src)
            with self.assertRaises(ValueError):
                v.stage(bad, profile_path, out)
            v.stage(src, profile_path, out)
            saved = root / "Kut-Stand-V4-OPC" / v.PAIR_PROFILE
            self.assertEqual(v.validate(saved.read_bytes(), pair=True), 119)
            self.assertEqual(profile_path.read_bytes(), mbp)
            self.assertEqual({k: (src / k).read_bytes() for k in files}, files)
            self.assertEqual({k: (out / k).read_bytes() for k in files}, v.transform(files, mbp))
            self.assertEqual(list((out / "Scripts" / "Compiled").iterdir()), [])
            with self.assertRaises(ValueError):
                v.stage(src, profile_path, out)

    def test_existing_profile_only(self):
        files, mbp = example()
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            src = root / "Kut-Stand-Check"
            (src / "Scripts").mkdir(parents=True)
            for k, data in files.items():
                (src / k).write_bytes(data)
            profile_path = root / "original.mbp"
            profile_path.write_bytes(mbp)
            out = root / "Kut-Stand-V4-117"
            with self.assertRaises(ValueError):
                v.stage(src, profile_path, out)
            with self.assertRaises(ValueError):
                v.stage(src, profile_path, root / "Kut-Stand-V4", keep_117=True)
            v.stage(src, profile_path, out, keep_117=True)
            self.assertEqual(list(root.rglob("*.mbp")), [profile_path])
            self.assertFalse((root / (out.name + "-OPC")).exists())
            self.assertEqual(profile_path.read_bytes(), mbp)
            self.assertEqual({k: (src / k).read_bytes() for k in files}, files)
            full = v.transform(files, mbp)
            compat = {k: (out / k).read_bytes() for k in files}
            # The field IDs change. Scripts and the checks for both version
            # words must be identical even if neither word can be subscribed.
            self.assertEqual({k for k in full if compat[k] != full[k]}, {v.SVR, v.PAGES_FILE})

            def addresses(data):
                return {r["address"] for r in v.Layout(data[v.SVR]).run().records if r["external"]}

            excluded = {base + tag for base in (v.KUT, v.PREFIX) for tag in v.VERSION_TAGS}
            self.assertEqual(addresses(compat), addresses(full) - excluded)
            self.assertEqual(len(addresses(compat)), 194)
            with self.assertRaises(ValueError):
                v.stage(src, profile_path, out, keep_117=True)

    def test_refuses_changed_profile_and_draft(self):
        files, _ = example()
        altered = profile(
            lambda nodes: next(
                t for t in nodes[1]["device"]["tag"] if t["NameInTree"] == "Pump1AutoMember"
            ).update(Access="ReadWrite")
        )
        with self.assertRaises(ValueError):
            v.transform(files, altered)
        with self.assertRaises(ValueError):
            sc.direct_draft(SP_SRC.read_text("utf-8-sig").replace("SpControlGate(", "OtherGate("))

    def test_only_operator_input_can_submit_a_setting(self):
        files, mbp = example()
        built = v.transform(files, mbp)
        events = {name: "\n".join(lines) for _, name, _, lines in sc.parse_scripts(built[v.SCRIPT])}
        fields = {t.name: t for row in v.layout().values() for t in row if t.field}
        self.assertEqual(len(fields), 12)
        self.assertEqual(
            {name for name, body in events.items() if "PairEdit(" in body and name != "StationDiagnostics"},
            {name + "_Event" for name in fields},
        )
        for site in (0, 1):
            for slot, key in enumerate(("SPIn", "HzIn1", "HzIn2", "HzIn3", "HzIn4", "FollowIn")):
                name = f"P3{site}{key}"
                expected = f"PairEdit({site},{slot},{name}Buf.AsStr,GetClientName,GetUserName,GetUserID);"
                self.assertEqual(events[name + "_Event"], "begin\n  " + expected + "\nend.")
                self.assertTrue(fields[name].operator and fields[name].hidden)
        body = sc.procedures([6, 7])
        self.assertNotIn("Задать", body)
        self.assertNotIn("Задать", [t.caption for row in v.layout().values() for t in row])
        finish = body.split("procedure PairFinish(", 1)[1].split("\nend;", 1)[0]
        self.assertIn("OshRemoteConfirm(", finish)
        for call in ("PairSendPressure(", "PairSendHz("):
            self.assertNotIn(call, finish)
            self.assertEqual(body.count(call), 2)  # declaration and one call in PairEdit
            self.assertIn(call, body.split("procedure PairEdit(", 1)[1].split("\nend;", 1)[0])

    def test_no_cross_station_events(self):
        panels = v.layout()
        controls = {t.name: t for row in panels.values() for t in row if t.action}
        self.assertEqual(len(controls), sum(bool(t.action) for row in panels.values() for t in row))
        for site in (0, 1):
            for tile in panels[v.PAGES[site]]:
                if tile.operator:
                    self.assertTrue(tile.hidden)
                    self.assertIn("(" + str(site) + ",", tile.action)
                self.assertNotIn("АВТО", tile.caption if tile.operator else "")
            self.assertEqual(len([t for t in panels[v.PAGES[site]] if t.field]), 6)
            for n in range(1, 5):
                for event, prefix in (("Start", 10), ("Stop", 20)):
                    self.assertIn(f"PairChoose({site},{prefix + n},", controls[f"P3{site}{event}{n}"].action)
            self.assertIn(f"PairAutoDecide({site},True,", controls[f"P3RChoice{site}3"].action)
            self.assertIn(f"PairDecide({site},True,", controls[f"P3{site}Accept"].action)
            chart = [t for t in panels["PageUiCharts"] if t.name.startswith(f"P3GHours{site}")]
            self.assertEqual([t.caption for t in chart], ["1 ч", "6 ч", "24 ч", "48 ч"])
            self.assertTrue(all(f"PairTrend({site}," in t.action for t in chart))
        for tile in controls.values():
            if any(x in tile.action for x in ("PairChoose(", "PairDecide(", "PairAutoDecide(", "PairEdit(")):
                self.assertTrue(tile.hidden and tile.operator)
                self.assertIn("GetClientName,GetUserName,GetUserID", tile.action)

    def test_package_hashes_and_isolation(self):
        from io import BytesIO
        from zipfile import ZipFile

        import package_oshsky_pair_v3 as package

        content = package.kit()
        with ZipFile(BytesIO(content)) as z:
            self.assertIsNone(z.testzip())
            self.assertFalse(
                any(
                    Path(n).suffix.lower() in (".mbp", ".spr", ".ssc", ".srx", ".ssr", ".svr", ".swn")
                    for n in z.namelist()
                )
            )
            for key, body in package.sources().items():
                self.assertEqual(z.read("Kut-Stand-V4-Office/" + key), body)

    def test_sparse_ids_and_cursor_inside_occupied_range(self):
        self.assertEqual(v.free_block(181, [0, 5, 1000000], 47), 181)
        self.assertEqual(v.free_block(181, [180, 181, 200, 249, 360], 47), 201)
        self.assertEqual(v.free_block(181, [228, 250, 297, 999999], 47), 298)
        for cursor, used in ((-1, [1]), (2, [2, 2]), (2**63 - 40, [40])):
            with self.assertRaises(ValueError):
                v.free_block(cursor, used, 47)
        files, mbp = example()
        files[v.SVR] = pair.I64(88) + files[v.SVR][8:]
        original = v.Layout(files[v.SVR]).run().records
        scripts = pair.parse_scripts(files[v.SCRIPT])
        built = v.transform(files, mbp)
        after = v.Layout(built[v.SVR]).run().records
        self.assertEqual(after[: len(original)], original)
        events = pair.parse_scripts(built[v.SCRIPT])
        self.assertEqual([e[:3] for e in events[: len(scripts)]], [e[:3] for e in scripts])
        for key, ids in ((v.SVR, [r["id"] for r in after]), (v.SCRIPT, [r[0] for r in events])):
            self.assertEqual(len(ids), len(set(ids)))
            self.assertNotIn(int.from_bytes(built[key][:8], "little", signed=True), ids)

    def test_saved_bench_label_without_name(self):
        files, mbp = example()
        data = files[v.PAGES_FILE]
        marker = b"\x04\x00" + pair.string("BenchSpLabel")
        self.assertEqual(data.count(marker), 1)
        blank = b"\x04\x00" + pair.string("")
        files[v.PAGES_FILE] = data.replace(marker, blank)
        files[v.SVR] = pair.I64(181) + files[v.SVR][8:]
        before = v.page_span(files[v.PAGES_FILE], "PageControlBench")[2][""][0]
        self.assertEqual(len(before), 186)
        built = v.transform(files, mbp)
        after = v.page_span(built[v.PAGES_FILE], "PageControlBench")[2][""][0]
        self.assertEqual(after, before[:35] + bytes(2) + before[37:])
        for off in (1, 6 + 62, 6 + 75, 6 + 111, 6 + 145):
            changed = bytearray(files[v.PAGES_FILE])
            changed[data.index(marker) + off] ^= 1
            with self.assertRaises(ValueError):
                v.page_span(bytes(changed), "PageControlBench")
        with self.assertRaises(ValueError):
            v.page_span(data.replace(b"\x04\x00" + pair.string("BenchSPLabel"), blank), "PageControlBench")

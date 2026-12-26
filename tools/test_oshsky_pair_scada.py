import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import unittest

from _runtime import fpc, fpc_units, SCADA_SEED
import prepare_oshsky_pair_scada as pair
from prepare_oshsky_trends import MAIN, Trends, prepare
from test_oshsky_trends import fixture, variables
from verify_scada_variable_metadata_native import Layout


def native_vars():
    raw = (SCADA_SEED / "Variables.svr").read_bytes()
    ref = next(v for v in Layout(raw).run().records if v["external"] and v["type"] == 7)
    rest = raw[ref["address_position"] + len(pair.string(ref["address"], True)) : ref["end"]]
    body = []
    for i, name in enumerate(pair.ITEMS):
        if name in pair.VERSION_TAGS:
            continue
        body.append(
            pair.string("Old" + name)
            + struct.pack("<qI", i + 40, i * 4 + 10020)
            + pair.string("codex.Device1." + name, True)
            + rest
        )
    return (
        struct.pack("<qI", 100, 2)
        + variables()[12:]
        + pair.string("Station")
        + struct.pack("<BII", 0, 9040, len(body))
        + b"".join(body)
        + bytes(4)
    )


class Pair(unittest.TestCase):
    def test_addresses_and_history(self):
        src = native_vars()
        native = prepare(fixture(), src)
        result = pair.variables(src)
        rows = Layout(result).run().records
        ids = {r["name"]: r["id"] for r in rows}
        self.assertEqual(
            {v["address"] for v in rows if v["external"] and v["name"].startswith("Bench")},
            {pair.PREFIX + t for t in pair.ITEMS},
        )
        self.assertEqual(len(ids), len(rows))
        self.assertFalse(any("Reset" in name for name in ids))
        self.assertIn("BenchRemoteConfirm", ids)
        self.assertIn("BenchPressureSP_Command", ids)
        new = pair.trends(native, result)
        check = Trends(new).run()
        self.assertEqual(check.groups[MAIN], Trends(native).run().groups[MAIN])
        self.assertEqual(
            [r.variable for r in check.groups[pair.GROUP].rows],
            [ids["Bench" + name] for name in pair.SOURCES],
        )
        self.assertEqual(len({r.color for r in check.groups[pair.GROUP].rows}), 6)
        for fn in [
            lambda: pair.variables(result),
            lambda: pair.trends(new, result),
            lambda: pair.variables(
                src.replace(
                    "codex.Device1.MapVersion".encode("utf-16le"),
                    "other.Device1.MapVersion".encode("utf-16le"),
                )
            ),
        ]:
            with self.assertRaises(ValueError):
                fn()

    def test_layout(self):
        b = pair.Builder(json.loads((pair.ROOT / "ui/native-console/catalog.json").read_text("utf8")))
        events = {name: i for i, name in enumerate(pair.controls() | pair.inputs(), 1)}
        drafts = {name: i for i, name in enumerate(pair.ENTRY, 100)}
        data = pair.bench_page(b, 12, events, drafts)
        self.assertEqual(len(b.objects), 63)
        self.assertEqual(len(list(pair.text_objects(data))), 59)
        for name, event in events.items():
            if name in pair.ENTRY:
                self.assertEqual(pair.field_info(data, name), (drafts[name], event))
                continue
            body, _, _, click = pair.text_bounds(data, name)
            self.assertEqual(click, event)
            self.assertEqual(data[body + 62 : body + 76], struct.pack("<BIqB", 3, 1, 0, 0))
        controls = {x["name"] for x in b.objects}
        self.assertEqual(len(controls), len(b.objects))
        self.assertTrue(
            set(re.findall(r"\b(Bench\w+)\.(?:Text|Enabled)", pair.bench_code()))
            <= controls | {"BenchOverview"}
        )
        rects = []
        for o in b.objects[1:]:
            self.assertEqual(o["event"], events.get(o["name"], -1))
            x, y, w, h = o["rect"]
            self.assertTrue(0 <= x < x + w <= 1920 and 64 <= y < y + h <= 1030)
            for a, c, u, v in rects:
                self.assertTrue(x >= a + u or a >= x + w or y >= c + v or c >= y + h)
            rects.append((x, y, w, h))

    def test_pascal_two_sources(self):
        declarations, logic = pair.control_code()
        timer = pair.TIMER.split("procedure BenchHistoryOpen", 1)[0]
        code = pair.bench_code() + "\n" + logic + "\n" + timer
        station = (pair.ROOT / "artifacts/station-freshness-03/scripts/StationDiagnostics.txt").read_text(
            "utf8"
        )
        route = station[station.index("RouteStaleSeconds =") : station.index("function ProcessWord(")]
        controls = sorted(set(re.findall(r"\b(Bench\w+)\.(?:Text|Enabled)", code)))
        trends = ["Bench" + n for n in pair.SOURCES]
        self.assertEqual(set(re.findall(r"\b(Bench\w+)\.Value:=", code)), set(trends))
        program = (Path(__file__).parent / "fixtures/oshsky-bench-observation.pas.in").read_text("utf8")
        events = pair.controls()
        cases = []
        for n in range(1, 5):
            for label, action in [("Start", 10 + n), ("Stop", 20 + n)]:
                step = len(cases) + 1
                cases.append(f"""
  Put('RemotePhase',0); Put('RemoteAliveCounter',{30 + step}); Tick({30 + step}); BenchOshRemoteObserve;
  {events["BenchRemote" + label + str(n)]}
  if (Sel.Writes<>{step}) or (Sel.Value<>{action}) then Halt(30);
  Put('RemotePhase',1); Put('RemoteAction',{action}); Put('RemoteTicket',{100 + step});
  BenchOshRemoteObserve;
  if not BenchRemoteConfirmButton.Enabled then Halt(31);
  {events["BenchRemoteConfirmButton"]}
  if (Ack.Writes<>{step}) or (Ack.Value<>{100 + step}) then Halt(32);
  if BenchRemoteConfirmButton.Enabled then Halt(33);
""")
        for name, part in dict(
            CLICK_TESTS="\n".join(cases),
            CONTROLS=",".join(controls),
            TRENDS=",".join(trends + list(pair.DRAFT)),
            FIELDS=",".join(pair.ENTRY),
            HZ_TESTS="\n".join(
                f"""
  F:=GetVariableByAddress('Стенд.Device1.'+BenchHzKey({i}));
  if not {name}.Enabled or (F.Writes<>0) then Halt(54);
  BenchHzDraft{i}.Value:='3{i},5';
  {action}
  {action}
  if (F.Writes<>1) or (F.Value<>{305 + i * 10}) then Halt(55);
  BenchFrequencyObserve;
  if {name}.Enabled or not BenchHzPending[{i}] then Halt(56);
  Put(BenchHzKey({i}),{305 + i * 10}); BenchFrequencyObserve;
  if not BenchHzPending[{i}] then Halt(63);
  Tick({105 + i}); BenchFrequencyObserve;
  if not {name}.Enabled or BenchHzPending[{i}] or (F.Writes<>1) then Halt(57);
  {action}
  if F.Writes<>1 then Halt(58);
"""
                for i, (name, action) in enumerate(pair.inputs().items(), 1)
            ),
            GLOBALS=declarations,
            ROUTE="const " + route,
            MODE=pair.MODE,
            BENCH=code,
            INIT="\n".join(t + ":=TM_Variable.Create;" for t in trends + list(pair.DRAFT))
            + "\n"
            + "\n".join(t + ":=TM_Field.Create;" for t in pair.ENTRY),
            CLEAN="\n".join(t + ".Free;" for t in trends + list(pair.DRAFT) + list(pair.ENTRY)),
        ).items():
            program = program.replace("@@" + name + "@@", part)
        with tempfile.TemporaryDirectory() as path:
            src = Path(path) / "check.pas"
            src.write_text(program, encoding="utf8")
            compiler = fpc()
            run = subprocess.run(
                [
                    str(compiler),
                    "-Mdelphi",
                    "-Cr",
                    "-Co",
                    *["-Fu" + str(x) for x in fpc_units(compiler)],
                    str(src),
                ],
                cwd=path,
                capture_output=True,
                text=True,
                timeout=25,
            )
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            run = subprocess.run(
                [str(Path(path) / "check")], cwd=path, capture_output=True, text=True, timeout=10
            )
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


def example_files():
    """Native 2.6.15 records with the saved console's damaged zero-mode literals."""
    from prepare_oshsky_station_display import mode_lines, MEMBERSHIP

    builder = pair.Builder(json.loads((pair.ROOT / "ui/native-console/catalog.json").read_text("utf8")))
    operator = builder.build_module()
    operator = operator[: operator.index("procedure OperatorUiUpdate;\nvar Index")]
    operator += """
procedure R3Update;
begin
  if not UiWord(0,'StationMode',Mode) then Mode:=-1;
  R4LinkText.Text:=Reason;
"""
    operator += "\n".join(mode_lines("ProcessTitle") + MEMBERSHIP).encode("ascii", "replace").decode("ascii")
    operator += """
  R3Wait.Text:=WaitText;
end;
procedure OperatorUiUpdate;
begin
  R3Update;
  WndR4Heading.Text:=ProcessTitle.Text;
  WndR4LinkText.Text:=R4LinkText.Text;
end;
end."""
    diag = """interface
function StationModeName(Code: Int64): string;
implementation
const ProcessOPCHost='localhost'; ProcessOPCServer='InSAT.ModbusOPCServer.DA';
function StationModeName(Code: Int64): string;
begin
  case Code of
    0: Result := 'СТОП';
    10, 11, 12: Result := 'АВТО';
    20, 21, 22: Result := 'РУЧНОЙ';
    90: Result := 'ОШИБКА СЕЛЕКТОРА';
  end;
end;
function StationModeNote(Code: Int64): string;
begin
  if Code=0 then Result := 'Выбран СТОП. Состояние ПЧ показано отдельно.';
end;
{ SpControlActor SpControlSeconds SpPressureValid OshRemoteConfirm OshRemotePrepare }
end."""

    def call(code):
        return "begin\n  " + code + ";\nend."

    scripts = {
        "StationDiagnostics": diag,
        "OperatorConsole": operator,
        "StationDiagnosticsTimer": call("OshRemoteObserve"),
        "RemoteConnected_Event": call("OshRemoteClientConnected"),
        "RemoteAutoStart_Event": call("OshRemotePrepare(1,GetClientName,GetUserName,GetUserID)"),
        "Unchanged": call("Other"),
    }
    data = pair.I64(10) + pair.string("") + pair.U32(0) + pair.U32(len(scripts))
    for i, (name, text) in enumerate(scripts.items()):
        data += pair.I64(i) + pair.string(name, True) + bytes(17) + pair.pack(text.splitlines())

    def text(name, caption, x, y, w, h):
        return builder.text(name, caption, (x, y, w, h))

    page = pair.I64(12) + pair.U32(4)
    page += builder.page(
        "PageProcess",
        "Станция",
        0,
        [
            text("ProcessTitle", "Станция  ·  насосная группа", 54, 84, 1190, 58),
            text("R3Wait", "Таймер", 54, 240, 990, 39),
            text("R3Summary", "Аварии", 1074, 241, 790, 34),
        ],
    )
    page += builder.page(
        "PageUiOverview",
        "Все станции",
        1,
        [
            text("UiRow0Name", "Ошский", 70, 245, 350, 65),
            text("UiOverviewCount0", "Станций 1", 70, 160, 1050, 54),
        ],
    )
    page += builder.page(
        "PageDiagnostics",
        "Диагностика",
        2,
        [text("OdMode", "СТОП", 200, 205, 220, 60), text("OdPath", "Ошский  /  Экран", 300, 100, 300, 40)],
    )
    page += builder.page(
        "PageRemoteControl", "Пуск / Стоп", 3, [text("RemoteTitle", "Ошский · Пуск / Стоп", 54, 70, 950, 64)]
    )
    win = text("WndR4Heading", "Станция", 50, 26, 500.5, 31.2)
    var = native_vars()
    return dict(zip(pair.INPUTS, (data, page, win, var, prepare(fixture(), var)), strict=True))


class FullStage(unittest.TestCase):
    def test_offline(self):
        from test_oshsky_pair_opc import profile

        original = example_files()
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            src = root / "Projects" / "Station"
            (src / "Scripts").mkdir(parents=True)
            dest = root / "private"
            for key, body in original.items():
                (src / key).write_bytes(body)
            opc = root / "saved.mbp"
            opc.write_bytes(profile(lambda nodes: nodes[1].update(IPPort="50008")))
            with self.assertRaises(ValueError):
                pair.stage(src, opc, dest)
            self.assertFalse(dest.exists())
            saved = profile()
            opc.write_bytes(saved)
            with self.assertRaises(ValueError):
                pair.stage(src, opc, src.parent / "Other")
            self.assertEqual(pair.stage(src, opc, dest), 21)
            self.assertEqual({k: (src / k).read_bytes() for k in original}, original)
            self.assertEqual(
                {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()},
                set(original) | {"MasterOPC/" + pair.PROFILE},
            )
            self.assertFalse((dest / "Scripts/Compiled/program.exs").exists())
            self.assertEqual(opc.read_bytes(), saved)
            drafts = pair.draft_ids((dest / "Variables.svr").read_bytes())
            pages = (dest / "Pages.spg").read_bytes()
            names = {
                name: pages[pos + 4 : end].decode("utf-16le")
                for name, _, pos, end, _ in pair.text_objects(pages)
            }
            self.assertEqual(names["ProcessTitle"], pair.SITE)
            self.assertEqual(names["UiRow0Name"], pair.SITE)
            self.assertEqual(names["OdPath"], pair.SITE + "  /  Экран")
            self.assertEqual(names["RemoteTitle"], pair.SITE + " · Пуск / Стоп")
            self.assertIn("Режим работы: Нет данных", names["CabinetSelector"])
            self.assertEqual(names["R3Summary"], "Аварии")
            curr = pair.parse_scripts((dest / "Scripts/Scripts.ssc").read_bytes())
            old = pair.parse_scripts(original[pair.INPUTS[0]])
            self.assertEqual(curr[4:6], old[4:6])
            console = "\n".join(curr[1][3])
            self.assertNotIn("????", console)
            self.assertIn("CabinetSelector.Text:='Режим работы: '+CabinetModeName(Live,Mode)", console)
            self.assertEqual(console.count("Участие в АВТО:"), 3)
            self.assertEqual(console.count("R3Wait.Text:=WaitText;"), 1)
            self.assertIn(pair.SITE, console)
            self.assertIn("Не выбран", "\n".join(curr[0][3]))
            for ident, name, _, body in curr[6:]:
                key = name.removesuffix("_Event")
                if key in drafts:
                    self.assertEqual(pair.field_info(pages, key), (drafts[key], ident))
                    self.assertEqual(body[1].strip(), pair.inputs()[key])
                else:
                    self.assertEqual(pair.text_bounds(pages, key)[3], ident)
                self.assertNotIn("codex", "\n".join(body))
            with self.assertRaises(ValueError):
                pair.stage(src, opc, dest)
            with self.assertRaises(ValueError):
                pair.pages(pages, {}, {})

    def test_simple_editor_frequency_digit(self):
        # The 2.6.15 compiler rejected Ord(S[I])-Ord('0') even though FPC accepts it.
        raw, _ = pair.scripts(example_files()[pair.INPUTS[0]])
        (diagnostics,) = [r[3] for r in pair.parse_scripts(raw) if r[1] == "StationDiagnostics"]
        text = "\n".join(diagnostics)
        parse = text[text.index("function BenchParseHz(") : text.index("function BenchFrequencyGate")]
        self.assertNotRegex(parse, r"(?i)\bOrd\s*\(")
        guard = "if (S[I]<'0') or (S[I]>'9') then Exit;"
        digit = "Raw:=Raw*10+StrToInt(Copy(S,I,1));"
        self.assertEqual(parse.count(digit), 1)
        self.assertLess(parse.index(guard), parse.index(digit))

    def test_office_no_profile(self):
        original = example_files()
        with tempfile.TemporaryDirectory() as root:
            src = Path(root) / "Projects" / "FullBuild"
            dest = Path(root) / "Display"
            (src / "Scripts").mkdir(parents=True)
            for key, body in original.items():
                (src / key).write_bytes(body)
            with self.assertRaisesRegex(ValueError, "сохранённый профиль"):
                pair.stage(src, None, dest)
            self.assertFalse(dest.exists())
            result = subprocess.run(
                [sys.executable, "-B", pair.__file__, "--view-only", src, dest],
                capture_output=True,
                timeout=25,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual({k: (src / k).read_bytes() for k in original}, original)
            self.assertEqual(
                {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()}, set(original)
            )
            raw = (dest / "Variables.svr").read_bytes()
            tags = [v["address"] for v in Layout(raw).run().records if v["address"].startswith(pair.PREFIX)]
            self.assertEqual(len(tags), 25)
            self.assertFalse(
                any(re.search("Remote|_Command|ManualCodeVersion|ManualOutputsVersion", tag) for tag in tags)
            )
            rows = pair.parse_scripts((dest / "Scripts/Scripts.ssc").read_bytes())
            self.assertEqual(len(rows[6:]), 21)
            self.assertEqual([r[3][1].strip() for r in rows[6:-2]], ["BenchConnected;"] * 19)
            diag = "\n".join(rows[0][-1])
            self.assertNotIn("BenchEditFrequency", diag)
            self.assertNotIn("BenchRemoteWrite", diag)
            self.assertNotIn("BenchAdjust", diag)
            self.assertEqual(
                set(re.findall(r"\b(\w+)\.Value\s*:=", diag)),
                set(pair.DRAFT) | {"Bench" + t for t in pair.SOURCES},
            )
            for key in (*pair.controls(), *pair.ENTRY):
                self.assertIn(key + ".Enabled:=False;", diag)
            self.assertIn("BenchHistoryOpen", diag)
            self.assertEqual(
                Trends((dest / "Trends.str").read_bytes()).run().groups[MAIN],
                Trends(original["Trends.str"]).run().groups[MAIN],
            )

    def test_extended_overview(self):
        from build_native_operator_console_01 import native_navigation_grid_pages, repair_visual_page_style
        from native_overview_panel import overview_pages
        from native_station_card import station_card_pages

        seed = (pair.ROOT / "artifacts/operator-console-native-01/Pages.spg").read_bytes()
        native = station_card_pages(
            overview_pages(native_navigation_grid_pages(repair_visual_page_style(seed, True)))
        )
        key = pair.string("PageUiOverview")
        _, end, geometry = pair.page_texts(native, "PageUiOverview")
        original = example_files()
        pg = original["Pages.spg"]
        pg = (
            pg[: pg.index(key)]
            + native[native.index(key) : end]
            + pg[pair.page_texts(pg, "PageUiOverview")[1] :]
        )
        _, events = pair.scripts(original["Scripts/Scripts.ssc"])
        drafts = pair.draft_ids(pair.variables(original["Variables.svr"]))
        result = pair.pages(pg, events, drafts)
        new = pair.page_texts(result, "PageUiOverview")[2]
        x, y, w, h = new.pop("BenchOverview")
        self.assertEqual(new, geometry)
        self.assertGreaterEqual(y, new["UiOverviewHelp"][1] + new["UiOverviewHelp"][3])
        self.assertLessEqual(y + h, 1030)
        self.assertEqual(pair.text_bounds(result, "BenchOverview")[3], events["BenchOverview"])
        with self.assertRaisesRegex(ValueError, "Нет свободной строки"):
            pair.overview_row(dict(geometry, Extra=(280, 820, 1600, 260)))

    def test_title_band_and_timer(self):
        pg = example_files()["Pages.spg"]
        b = pair.Builder(json.loads((pair.ROOT / "ui/native-console/catalog.json").read_text("utf8")))
        old = pair.page_texts(pg, "PageProcess")[2]
        status = b.text("R4LinkText", "Нет данных", (850, 84, 980, 58))
        # A previously overlapping title becomes narrower to free room for the mode.
        off, end, bounds = pair.page_texts(pg, "PageProcess")
        pg = pg[:off] + pair.U32(len(bounds) + 1) + pg[off + 4 : end] + status + pg[end:]
        result = pair.station_mode(pg, b)
        new = pair.page_texts(result, "PageProcess")[2]
        self.assertEqual(old["R3Wait"], new["R3Wait"])
        x, y, w, h = new["CabinetSelector"]
        self.assertLessEqual(x + w, new["R4LinkText"][0])
        self.assertGreaterEqual(x, new["ProcessTitle"][0] + new["ProcessTitle"][2])
        short = bytearray(pg)
        struct.pack_into("<f", short, pair.text_bounds(pg, "ProcessTitle")[0] + 16, 650)
        second = pair.page_texts(pair.station_mode(bytes(short), b), "PageProcess")[2]
        self.assertEqual(second["R3Summary"], old["R3Summary"])
        self.assertGreaterEqual(
            second["R3Wait"][0], second["CabinetSelector"][0] + second["CabinetSelector"][2]
        )
        struct.pack_into("<f", short, pair.text_bounds(pg, "R3Wait")[0] + 16, 500)
        with self.assertRaisesRegex(ValueError, "Свободное поле"):
            pair.station_mode(bytes(short), b)

    def test_fullbuild_background_and_obstacles(self):
        pg = example_files()["Pages.spg"]
        b = pair.Builder(json.loads((pair.ROOT / "ui/native-console/catalog.json").read_text("utf8")))
        off, end, bounds = pair.page_texts(pg, "PageProcess")

        def with_objects(*more):
            return (
                pg[:off] + pair.U32(len(bounds) + len(more)) + pg[off + 4 : end] + b"".join(more) + pg[end:]
            )

        canvas = (0, 64, 1920, 1016)
        surface = b.text("R4Surface", "", canvas)
        status = b.text("R4LinkText", "Связь", (850, 84, 1015, 58))
        old = with_objects(surface, status)
        result = pair.station_mode(old, b)
        before = pair.page_texts(old, "PageProcess")[2]
        after = pair.page_texts(result, "PageProcess")[2]
        for k in ("R4Surface", "R4LinkText", "R3Wait", "R3Summary"):
            self.assertEqual(before[k], after[k])
        x, y, w, h = after["CabinetSelector"]
        self.assertLessEqual(x + w, after["R4LinkText"][0])
        self.assertGreaterEqual(x, sum(after["ProcessTitle"][::2]))
        for obstacle in (
            b.text("R4Surface", "Состояние", canvas),
            b.text("R4Surface", "", canvas, event=27),
            b.text("R4Surface", "", (0, 64, 1500, 660)),
            b.text("OtherSurface", "", canvas),
        ):
            with self.assertRaisesRegex(ValueError, "Свободное поле"):
                pair.station_mode(with_objects(status, obstacle), b)

    def test_measured_process_layer(self):
        # Actual saved FullBuild rectangles. R3Wait has an event. ProcessTitle is
        # on the old page under R4Surface and does not occupy the visible heading.
        files = example_files()
        pg = files["Pages.spg"]
        b = pair.Builder(json.loads((pair.ROOT / "ui/native-console/catalog.json").read_text("utf8")))
        page = [
            b.text("UiMainBackground", "", (0, 64, 1920, 1016)),
            b.text("UiMainSidebar", "", (0, 64, 248, 972)),
            b.text("UiMainHeading", "", (280, 72, 1600, 60)),
            b.text("ProcessTitle", "Станция · насосная группа", (280, 78, 1190, 58)),
            b.text("UiMainPanel0", "", (280, 252, 520, 172)),
            b.text("UiMainPanel1", "", (820, 252, 520, 172)),
            b.text("ProcessDetail", "Данные", (280, 190, 1600, 52)),
            b.text("ProcessPressureLabel", "Давление", (300, 266, 480, 32)),
            b.text("ProcessSetpointLabel", "Уставка", (840, 266, 480, 32)),
            b.text("R4Surface", "", (0, 64, 1920, 1016)),
            b.text("R4Heading", "Станция · насосная группа", (54, 83, 770, 48)),
            b.text("R4LinkText", "Связь", (850, 92, 1015, 34)),
            b.text("R3Wait", "", (54, 240, 990, 39), event=83),
            b.text("R3Summary", "Аварии", (1074, 241, 790, 34)),
        ]
        end = pair.page_texts(pg, "PageProcess")[1]

        def measured(rows):
            return pg[:12] + b.page("PageProcess", "Станция", 0, rows) + pg[end:]

        original = measured(page)
        before = pair.page_texts(original, "PageProcess")[2]
        _, events = pair.scripts(files["Scripts/Scripts.ssc"])
        drafts = pair.draft_ids(pair.variables(files["Variables.svr"]))
        result = pair.pages(original, events, drafts)
        after = pair.page_texts(result, "PageProcess")[2]
        self.assertEqual(pair.text_bounds(result, "R3Wait")[3], 83)
        for key, rect in before.items():
            if key != "R4Heading":
                self.assertEqual(after[key], rect)
        _, a, z, ev = pair.text_bounds(result, "R4Heading")
        self.assertEqual(result[a + 4 : z].decode("utf-16le"), pair.SITE)
        self.assertEqual(ev, -1)
        x, y, w, h = after["CabinetSelector"]
        self.assertEqual((y, h), (83, 48))
        self.assertLessEqual(x + w, 824)
        self.assertGreaterEqual(x, after["R4Heading"][0] + after["R4Heading"][2] + 12)
        for changed in (
            page + [b.text("R4Alert", "Авария", (504, 84, 228, 46))],
            page[:2] + [b.text("UiMainHeading", "Работает", (280, 72, 1600, 60))] + page[3:],
            page[:3] + [b.text("ProcessTitle", "Станция", (280, 78, 1190, 58), event=9)] + page[4:],
        ):
            with self.assertRaisesRegex(ValueError, "Свободное поле"):
                pair.station_mode(pair.display_names(measured(changed)), b)

    def test_refuse_modified_guard(self):
        operator = "\n".join(pair.parse_scripts(example_files()[pair.INPUTS[0]])[1][3])
        with self.assertRaises(ValueError):
            pair.console(operator.replace("Mode:=-1", "Mode:=0"))
        with self.assertRaises(ValueError):
            pair.console(operator.replace("M=1", "M=0"))
        with self.assertRaises(ValueError):
            pair.console(operator.replace("R4LinkText.Text:=Reason;", ""))


if __name__ == "__main__":
    unittest.main()

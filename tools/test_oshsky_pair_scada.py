import json
from pathlib import Path
import re
import struct
import subprocess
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
        events = {name: i for i, name in enumerate(pair.controls(), 1)}
        data = pair.bench_page(b, 12, events)
        self.assertEqual(len(pair.page_texts(data, "PageControlBench")[2]), 55)
        for name, event in events.items():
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
        code = pair.bench_code() + "\n" + logic
        controls = sorted(set(re.findall(r"\b(Bench\w+)\.(?:Text|Enabled)", code)))
        trends = ["Bench" + n for n in pair.SOURCES]
        self.assertEqual(set(re.findall(r"\b(Bench\w+)\.Value:=", code)), set(trends))
        program = (Path(__file__).parent / "fixtures/oshsky-bench-observation.pas.in").read_text("utf8")
        for name, part in dict(
            CONTROLS=",".join(controls),
            TRENDS=",".join(trends),
            GLOBALS=declarations,
            MODE=pair.MODE,
            BENCH=code,
            INIT="\n".join(t + ":=TM_Variable.Create;" for t in trends),
            CLEAN="\n".join(t + ".Free;" for t in trends),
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
            text("R3Wait", "Таймер", 54, 232, 980, 42),
            text("R3Summary", "Аварии", 1050, 232, 800, 42),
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
            opc.write_bytes(profile())
            with self.assertRaises(ValueError):
                pair.stage(src, opc, src.parent / "Other")
            self.assertEqual(pair.stage(src, opc, dest), 17)
            self.assertEqual({k: (src / k).read_bytes() for k in original}, original)
            self.assertEqual(
                {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()}, set(original)
            )
            self.assertFalse((dest / "Scripts/Compiled/program.exs").exists())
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
                self.assertEqual(pair.text_bounds(pages, name.removesuffix("_Event"))[3], ident)
                self.assertNotIn("codex", "\n".join(body))
            with self.assertRaises(ValueError):
                pair.stage(src, opc, dest)
            with self.assertRaises(ValueError):
                pair.pages(pages, {})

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

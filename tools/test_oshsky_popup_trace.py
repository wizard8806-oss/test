"""Preservation/refusal and memory-only popup diagnostic checks."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from audit_native_ui_navigation import scripts
import trace_oshsky_popup as probe

TOKEN = "OSHWIN_TEST0001"
CONSOLE = """unit OperatorConsole;
interface
procedure OperatorUiUpdate;
procedure UiOpenWindow(Index: Integer; const Client: string);
implementation
const UiStationCount = 1;
var
  UiUpdates: Integer;
function UiKey(Index: Integer): string;
begin Result := 'station_001'; end;
""" + probe.WINDOW_BODY + """
procedure OperatorUiUpdate;
var Index: Integer;
begin
  for Index := 0 to 0 do Inc(UiUpdates);
end;
end."""
EVENT = "begin\n  UiOpenWindow(0, GetClientName);\nend."


def archive(console=CONSOLE, event_id=24):
    def wide(value):
        raw = value.encode("utf-16le")
        return struct.pack("<I", len(raw) // 2) + raw
    rows = []
    for uid in range(107):
        name, text = "Protected" + str(uid), "begin\nend."
        if uid == 0:
            text = "begin\n  ProtectedWrite('данные 🧪');\nend."
        if uid == 7:
            name, text = "OperatorConsole", console
        if uid == 23:
            text = EVENT  # identical body must not be globally replaced
        if uid == event_id:
            name, text = "UiPopup0_OnClick", EVENT
        rows.append(struct.pack("<q", uid) + wide(name) +
                    bytes([uid]) * 17 + probe.pack(text.split("\n")))
    return struct.pack("<qIII", 107, 0, 0, 107) + b"".join(rows)


class PopupTraceTests(unittest.TestCase):
    def test_only_two_records_change_with_ids_and_metadata_preserved(self):
        original = archive()
        updated = probe.patch_scripts(original, TOKEN)
        old, new = scripts(original), scripts(updated)
        self.assertEqual([uid for uid in old if old[uid] != new[uid]], [7, 24])
        for uid in old:
            self.assertEqual(old[uid]["name"], new[uid]["name"])
            self.assertEqual(old[uid]["meta"], new[uid]["meta"])
        self.assertEqual(old[23], new[23])
        self.assertEqual(old[0], new[0])
        self.assertIn("'BOOT'", new[7]["body"])
        self.assertIn("'BEFORE_SHOW'", new[7]["body"])
        self.assertIn("'AFTER_SHOW'", new[7]["body"])

    def test_refuses_incompatible_or_repeated_diagnostics(self):
        for raw, token in (
            (archive(), "OSHWIN_'INJECTED"),
            (archive(), TOKEN + "\n"),
            (archive(event_id=25), TOKEN),
            (archive(CONSOLE.replace("if Window <> nil", "if Window = nil")), TOKEN),
            (archive(CONSOLE.replace("var Index: Integer;", "var Changed: Integer;")), TOKEN),
            (archive()[:-1], TOKEN),
            (archive() + b"X", TOKEN),
            (probe.patch_scripts(archive(), TOKEN), TOKEN),
        ):
            with self.subTest(token=token, length=len(raw)):
                with self.assertRaises((ValueError, UnicodeError)):
                    probe.patch_scripts(raw, token)

    def test_output_is_new_and_source_is_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, out = root / "source.ssc", root / "trace.ssc"
            original = archive()
            source.write_bytes(original)
            sha = hashlib.sha256(original).hexdigest()
            with self.assertRaises(ValueError):
                probe.prepare(source, out, "0" * 64, TOKEN)
            self.assertFalse(out.exists())
            report = probe.prepare(source, out, sha, TOKEN)
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(hashlib.sha256(out.read_bytes()).hexdigest(),
                             report["outputSHA256"])
            self.assertEqual(json.loads(Path(str(out) + ".json").read_text()), report)
            with self.assertRaises(ValueError):
                probe.prepare(source, out, sha, TOKEN)
            self.assertEqual(source.read_bytes(), original)

    def test_private_outputs_cannot_be_written_inside_git(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source.ssc"
            source.write_bytes(archive())
            repo = root / "repo"
            repo.mkdir()
            (repo / ".git").mkdir()
            (repo / ".git" / "HEAD").write_text("ref: refs/heads/test\n")
            with self.assertRaises(ValueError):
                probe.prepare(source, repo / "private.ssc",
                              hashlib.sha256(source.read_bytes()).hexdigest(), TOKEN)
            self.assertFalse((repo / "private.ssc").exists())

    def test_isolated_cli_help(self):
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(Path(probe.__file__)), "--help"],
            capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--expected-sha256", result.stdout)

    def test_pascal_trace_preserves_popup_branches_without_field_api(self):
        from _runtime import fpc, fpc_units
        try:
            compiler = fpc()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        console = probe.instrument_console(CONSOLE, TOKEN)
        api = """unit UiApi;
{$mode objfpc}{$H+}
interface
uses SysUtils;
type TM_Window = class public procedure ShowClient(Client: string); end;
var W: TM_Window; Logs, ProbeClient: string;
    Calls, ClientReads: Integer; RaiseLog, RaiseShow: Boolean;
function GetClientName: string;
function GetWindowByName(const Name: string): TM_Window;
procedure Log_Add(const Text: string; Timings: Boolean);
implementation
function GetClientName: string;
begin Inc(ClientReads); Result := ProbeClient; end;
function GetWindowByName(const Name: string): TM_Window;
begin Result := W; end;
procedure Log_Add(const Text: string; Timings: Boolean);
begin
  if RaiseLog then raise Exception.Create('synthetic log failure');
  Logs := Logs + Text + LineEnding;
end;
procedure TM_Window.ShowClient(Client: string);
begin
  if RaiseShow then raise Exception.Create('synthetic show failure');
  Inc(Calls);
end;
end."""
        event = probe.instrument_event(EVENT).removesuffix("end.") + "end;"
        program = """program PopupChecks;
{$mode objfpc}{$H+}
uses SysUtils,UiApi,UiConsole;
procedure Check(Value: Boolean; const Why: string);
begin if not Value then raise Exception.Create(Why); end;
procedure Click;
""" + event + """
begin
  W := TM_Window.Create;
  ProbeClient := 'PRIVATE_SYNTHETIC_CLIENT';
  OperatorUiUpdate; OperatorUiUpdate;
  Check(Logs = '[OSHWIN_TEST0001] BOOT' + LineEnding,'one boot');
  Logs := ''; Click;
  Check((Calls=1) and (ClientReads=1),'one call, one client read');
  Check(Pos('AFTER_SHOW',Logs)>0,'returned from show');
  Check(Pos(ProbeClient,Logs)=0,'client identity absent from log');
  Logs := ''; ProbeClient := ''; Click;
  Check(Calls=1,'empty client cannot show');
  Check(Pos('HELPER_CLIENT_EMPTY',Logs)>0,'empty caller distinguished');
  Logs := ''; UiOpenWindow(-1,'C'); UiOpenWindow(1,'C');
  Check(Calls=1,'bounds preserved');
  Check(Pos('INDEX_OUT_OF_RANGE',Logs)>0,'bounds distinguished');
  Logs := ''; W.Free; W := nil; ProbeClient := 'C'; Click;
  Check(Calls=1,'missing window cannot show');
  Check(Pos('WINDOW_MISSING',Logs)>0,'missing window distinguished');
  W := TM_Window.Create; Logs := ''; RaiseLog := True; Click;
  Check(Calls=2,'logging failure cannot block popup');
  RaiseLog := False; RaiseShow := True; Logs := '';
  try Click; Check(False,'show failure must propagate');
  except on E: Exception do
    Check(E.Message='synthetic show failure','same exception');
  end;
  Check(Pos('BEFORE_SHOW',Logs)>0,'before error');
  Check(Pos('AFTER_SHOW',Logs)=0,'no false success');
  W.Free;
  WriteLn('PASS memory-only popup trace branches');
end."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "UiApi.pas").write_text(api)
            console = console.replace("unit OperatorConsole;",
                                      "unit UiConsole;\n{$mode objfpc}{$H+}", 1)
            console = console.replace("interface\n", "interface\nuses UiApi;\n", 1)
            (root / "UiConsole.pas").write_text(console)
            (root / "PopupChecks.pas").write_text(program)
            cmd = [str(compiler), "-gl", "-Cr", "-Co", "-FE" + folder,
                   "-FU" + folder, "-Fu" + folder]
            cmd += ["-Fu" + str(p) for p in fpc_units(compiler)]
            compiled = subprocess.run(cmd + [str(root / "PopupChecks.pas")],
                                      capture_output=True, text=True, timeout=45)
            self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            suffix = ".exe" if sys.platform == "win32" else ""
            ran = subprocess.run([str(root / ("PopupChecks" + suffix))],
                                 capture_output=True, text=True, timeout=10)
            self.assertEqual(ran.returncode, 0, ran.stdout + ran.stderr)
            self.assertIn("PASS memory-only", ran.stdout)


if __name__ == "__main__":
    unittest.main()

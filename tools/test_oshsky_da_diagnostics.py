"""Test the diagnostics offline with two independent tag sets and rejected reads."""

from pathlib import Path
import subprocess
import tempfile
import unittest

from _runtime import fpc, fpc_units
from prepare_oshsky_da_diagnostics import MISSING, HELPER, pack, parse_scripts, patch, stage
from test_oshsky_pair_scada import example_files, pair


def scripts():
    raw, _ = pair.scripts(example_files()["Scripts/Scripts.ssc"])
    row = next(row for row in parse_scripts(raw) if row[1] == "StationDiagnostics")
    old = row[3]
    new = old.copy()
    position = new.index("procedure BenchPaint;")
    new[position:position] = ["procedure Details;", "begin", f"  OdCheck.Text := {MISSING};", "end;"]
    return raw.replace(pack(old), pack(new))


class DaDiagnostics(unittest.TestCase):
    def test_separate_copy(self):
        original = scripts()
        changed = patch(original)
        modified = [
            (a, b) for a, b in zip(parse_scripts(original), parse_scripts(changed), strict=True) if a != b
        ]
        ((old, new),) = modified
        self.assertEqual(old[:3], new[:3])
        self.assertEqual(new[1], "StationDiagnostics")
        body = "\n".join(new[3])
        self.assertIn("OdCheck.Text := KutDaDetails('codex.Device1.');", body)
        self.assertIn("if not Good then BenchStatus.Text:=KutDaDetails('Стенд.Device1.');", body)
        self.assertNotIn(MISSING, body)
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            project = root / "Projects" / "Kut-Stand"
            source = project / "Scripts" / "Scripts.ssc"
            source.parent.mkdir(parents=True)
            source.write_bytes(original)
            for target in [project / "X", project.parent / "old", root / "SERVERCFG" / "X"]:
                with self.assertRaises(ValueError):
                    stage(project, target)
            output = root / "local"
            self.assertEqual(stage(project, output), len(changed))
            self.assertEqual([f.name for f in output.iterdir()], ["Scripts.ssc"])
            self.assertEqual((output / "Scripts.ssc").read_bytes(), changed)
            with self.assertRaises(ValueError):
                stage(project, output)
            self.assertEqual(source.read_bytes(), original)

    def test_wrong_version_and_second_patch(self):
        data = scripts()
        for bad in [
            patch(data),
            pair.scripts(example_files()["Scripts/Scripts.ssc"])[0],
            data.replace("OdCheck.Text".encode("utf-16le"), "OdCheck.Data".encode("utf-16le")),
        ]:
            with self.assertRaises(ValueError):
                patch(bad)

    def test_cached_quality(self):
        helper = HELPER.read_text("utf8")
        self.assertNotRegex(
            helper, r"(?i)\.(?:Value|OriginalAsInt|Archiving|Enabled)\s*:=|\b(?:Write|Refresh|AddMessage)\b"
        )
        # No driver, network or write method exists in this model.
        src = (
            r"""program CheckDa;
{$mode delphi}{$H+}{$codepage utf8}
uses {$ifdef unix}cwstring,{$endif}SysUtils;
const ProcessOPCHost='host'; ProcessOPCServer='server';
      A='codex.Device1.'; B='Стенд.Device1.';
type TM_Variable=class
  ComputerName,OPCServerName,Address:string;
  Outer,IsGoodQuality:Boolean;
  DecimalMultiplier:Double;
  DecimalOffset:Integer;
  OriginalAsInt:Int64;
end;
var Tags:array[1..6] of TM_Variable; i:Integer; Line:string;
    FailRead:Boolean;
function GetVariableByAddress(const Name:string):TM_Variable;
var J:Integer;
begin
  if FailRead then raise Exception.Create('read');
  for J:=1 to 6 do if Tags[J].Address=Name then begin Result:=Tags[J]; Exit; end;
  Result:=nil;
end;
procedure Put(Index:Integer; const Name:string; Value:Int64);
begin
  Tags[Index]:=TM_Variable.Create;
  with Tags[Index] do begin
    Address:=Name; ComputerName:='HOST'; OPCServerName:='server';
    Outer:=True; IsGoodQuality:=True; OriginalAsInt:=Value; DecimalMultiplier:=1;
  end;
end;
"""
            + helper
            + r"""
begin
  Put(1,A+'MapVersion',32);Put(2,A+'PlcSchemaVersion',27110);Put(3,A+'PlcAliveCounter',65535);
  Put(4,B+'MapVersion',32);Put(5,B+'PlcSchemaVersion',27110);Put(6,B+'PlcAliveCounter',0);
  Line:=KutDaDetails(A);
  if Line<>'Карта 32 · Схема 27110 · Счётчик 65535' then Halt(1);
  if KutDaDetails(B)<>'Карта 32 · Схема 27110 · Счётчик 0' then Halt(2);
  Tags[4].OriginalAsInt:=31;
  Tags[5].IsGoodQuality:=False;
  Tags[6].Address:='other';
  if KutDaDetails(B)<>'Карта 31 ≠ 32 · Схема — нет GOOD · Счётчик — нет тега' then Halt(3);
  if KutDaDetails(A)<>Line then Halt(4);
  Tags[1].OPCServerName:='wrong';
  Tags[2].ComputerName:='wrong';
  Tags[3].DecimalOffset:=1;
  if KutDaDetails(A)<>'Карта — иной OPC · Схема — другой ПК · Счётчик — масштаб' then Halt(5);
  Tags[1].Outer:=False; Tags[2].ComputerName:='host'; Tags[2].OriginalAsInt:=3;
  Tags[3].DecimalOffset:=0; Tags[3].OriginalAsInt:=-1;
  if KutDaDetails(A)<>'Карта — без OPC · Схема 3 ≠ 27110 · Счётчик — вне шкалы' then Halt(6);
  FailRead:=True;
  if Pos('Карта — сбой',KutDaDetails(B))<>1 then Halt(7);
  for i:=1 to 6 do Tags[i].Free;
end.
"""
        )
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "diag.pas"
            path.write_text(src, encoding="utf8")
            compiler = fpc()
            result = subprocess.run(
                [compiler, "-Cr", "-Co", *[f"-Fu{d}" for d in fpc_units(compiler)], path],
                cwd=name,
                capture_output=True,
                timeout=25,
            )
            self.assertEqual(result.returncode, 0, result.stdout.decode() + result.stderr.decode())
            subprocess.run([path.with_suffix("")], cwd=name, check=True, timeout=5)


if __name__ == "__main__":
    unittest.main()

"""Use the public native fixture and its real copy/open reader, never a live project."""
from pathlib import Path
import unittest

from patch_oshsky_scada_radio_reader import pack, parse_scripts, patch
from prepare_oshsky_radio_labels import COPY_ERROR, OPEN_ERROR, UNKNOWN, label_errors, prepare


FIXTURE = Path(__file__).resolve().parents[1] / "source/scada-native-08/Scripts.ssc"


class RadioLabelsTests(unittest.TestCase):
    def setUp(self):
        self.source = patch(FIXTURE.read_bytes())

    def test_only_messages_changed(self):
        result = label_errors(self.source, 7)
        old = parse_scripts(self.source)
        new = parse_scripts(result)
        self.assertEqual([a[1] for a, b in zip(old, new) if a != b], ["StationRadioDiagnostics"])
        body = next(r[3] for r in new if r[1] == "StationRadioDiagnostics")
        self.assertEqual([line.strip() for line in body if COPY_ERROR in line or OPEN_ERROR in line],
                         [f"RadioUnknown('{label}');" for label in (COPY_ERROR, OPEN_ERROR)])
        restored = [line.replace(COPY_ERROR, UNKNOWN).replace(OPEN_ERROR, UNKNOWN) for line in body]
        self.assertEqual(result.replace(pack(body), pack(restored)), self.source)
        with self.assertRaisesRegex(ValueError, "original radio"):
            label_errors(result, 7)

    def test_wrong_version_and_inventory(self):
        with self.assertRaisesRegex(ValueError, "TEST_RO"):
            prepare(self.source)
        with self.assertRaisesRegex(ValueError, "inventory"):
            label_errors(self.source, 107)

    def test_modified_reader_is_rejected(self):
        for before, after in (("fomReset", "fomWrite"), ("radio.txt", "other.txt"), ("Exit;", "Skip;")):
            with self.subTest(before=before), self.assertRaises(ValueError):
                altered = self.source.replace(before.encode("utf-16-le"), after.encode("utf-16-le"))
                label_errors(altered, 7)


def exercise_pascal(data=None, extra_vars="", extra_tests="", test_helpers=""):
    """Linux only. Exercise the Pascal branches with controlled file API results."""
    if data is None:
        data = label_errors(patch(FIXTURE.read_bytes()), 7)
    body = next("\n".join(s[3]) for s in parse_scripts(data) if s[1] == "StationRadioDiagnostics")
    return exercise_reader(body, extra_vars, extra_tests, test_helpers)


def exercise_reader(body, extra_vars, extra_tests, test_helpers, extra_api="", file_prefix=""):
    import subprocess
    import tempfile
    from _runtime import fpc, fpc_units
    from validate_radio_display_01 import STUB

    variables = """
const GetUserFilesPath = '.'; fomReset = 0;
var FailCopy,FailOpen:Boolean; Copies,Opens,Closes,Cursor:Integer;
    Lines:array[0..9] of string;
"""
    variables += extra_vars
    api = """
function CopyFile(A,B:string;Overwrite:Boolean):Boolean;
begin Inc(Copies);Result:=not FailCopy;end;
function TextFileOpen(A,B:string;Mode:Integer;Page:TM_FileCodePage):Boolean;
begin Inc(Opens);Cursor:=0;Result:=not FailOpen;end;
function TextFileEof:Boolean;begin Result:=Cursor>=10;end;
function TextFileReadLn:string;begin Result:=Lines[Cursor];Inc(Cursor);end;
procedure TextFileClose;begin Inc(Closes);end;
""" + extra_api
    copy_error = COPY_ERROR.replace("radio.txt", file_prefix + "radio.txt")
    open_error = OPEN_ERROR.replace("radio-snapshot.txt", file_prefix + "radio-snapshot.txt")
    test = f"""program CheckReader;
{{$mode objfpc}}{{$H+}}{{$codepage utf8}}
uses cwstring,SysUtils,RadioStubs,RadioUi;
var N:Integer;
{test_helpers}
procedure Check(B:Boolean);begin Inc(N);if not B then raise Exception.Create(IntToStr(N));end;
procedure Tick;begin StationRadioUpdate;end;
procedure Hidden;begin Check(Pos('нет данных',DiagRadio.Text)>0);end;
begin
 DefaultSystemCodePage:=65001;FakeUnix:=1700000000;
 Lines[0]:='ARADIO1';Lines[1]:='SERVICE';Lines[2]:='0123456789abcdef0123456789abcdef';
 Lines[3]:='687';Lines[4]:='1700000000';Lines[5]:=Lines[4];Lines[6]:='0';
 Lines[7]:='20';Lines[8]:='2';Lines[9]:='11687';
 {extra_tests}
 Tick;Check(Pos('4G',DiagRadio.Text)>0);Check(Closes=1);
 FailCopy:=True;Tick;Hidden;Check(DiagRadioNote.Text='{copy_error}');Check(Opens=1);
 FailCopy:=False;FailOpen:=True;Tick;Hidden;Check(DiagRadioNote.Text='{open_error}');
 Check((Opens=2) and (Closes=1));
 FailOpen:=False;Lines[6]:='2';Tick;Hidden;Check(Pos('Модем не ответил',DiagRadioNote.Text)>0);
 Lines[6]:='0';Inc(FakeUnix,15);Tick;Check(Pos('4G',DiagRadio.Text)>0);
 Inc(FakeUnix);Tick;Hidden;Check(Pos('свежего подтверждения',DiagRadioNote.Text)>0);
 Lines[4]:=IntToStr(FakeUnix);Lines[5]:=Lines[4];Tick;Check(Pos('4G',DiagRadio.Text)>0);
 Check(Closes=5);WriteLn('PASS radio labels assertions=',N);
end.
"""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)
        (path / "RadioStubs.pas").write_text(STUB, encoding="utf-8")
        module = body.replace("interface\n", "interface\nuses SysUtils,RadioStubs;\n" + variables, 1)
        module = module.replace("implementation\n", "implementation\n" + api, 1)
        (path / "RadioUi.pas").write_text(
            "unit RadioUi;\n{$mode objfpc}{$H+}{$codepage utf8}\n" + module, encoding="utf-8")
        (path / "check.pas").write_text(test, encoding="utf-8")
        compiler = fpc()
        args = [str(compiler), "-Cr", "-Co", *("-Fu" + str(d) for d in fpc_units(compiler))]
        build = subprocess.run(args + ["check.pas"], cwd=path, capture_output=True, text=True, timeout=20)
        if build.returncode:
            raise RuntimeError(build.stdout + build.stderr)
        return subprocess.check_output([str(path / "check")], cwd=path, text=True, timeout=10).strip()


if __name__ == "__main__":
    unittest.main()

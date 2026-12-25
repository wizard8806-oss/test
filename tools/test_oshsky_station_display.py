"""Exercise the selector update on archived source fragments, without SCADA."""
from pathlib import Path
import os
import struct
import subprocess
import tempfile
import unittest

import prepare_oshsky_station_display as display
from _runtime import ROOT, fpc, fpc_units
from patch_oshsky_scada_radio_reader import pack, parse_scripts
from prepare_oshsky_station_display import (
    CAPTION, INPUTS, MEMBERSHIP, MODE_GROUP, change_console, heading, mode_lines, stage,
)
from prepare_oshsky_trends import MAIN, Trends, prepare
from test_oshsky_trends import fixture, variables

PAGE = "ProcessTitle"
WINDOW = "WndR4Heading"


def control(name, caption=CAPTION, click=-1, acl=bytes(5)):
    body = bytearray(141)
    size = (1190.0, 58.0) if name == PAGE else (500.5, 31.2)
    struct.pack_into("<ff", body, 16, *size)
    struct.pack_into("<q", body, 75, click)
    body[62:67] = acl
    return (struct.pack("<HI", 4, len(name)) + name.encode() + body +
            pack([caption])[4:] + bytes(9))


def fragments():
    diff = (ROOT/"assets/scada/oshsky-ux-r4/native-r3-r4-scripts.diff").read_text("utf8")
    return [line[1:] for line in diff.split("--- ", 2)[1].splitlines()
            if line.startswith("+") and not line.startswith("+++")]


def scripts(lines):
    # Keep a real native script record with its name and event metadata.
    raw = (ROOT/"source/scada-native-08/Scripts.ssc").read_bytes()
    # The legacy laboratory module writes its own title. Give it its own
    # name in this fixture, and separately test the duplicate writer below.
    raw = raw.replace("ProcessTitle".encode("utf-16le"), "OldDemoTitle".encode("utf-16le"))
    first, size = struct.unpack_from("<qI", raw)
    at = 16 + size
    count, = struct.unpack_from("<I", raw, at)
    extra = struct.pack("<q", first) + pack(["OperatorConsole"])[4:] + bytes(17) + pack(lines)
    return (struct.pack("<q", first+1) + raw[8:at] + struct.pack("<I", count+1)
            + raw[at+4:] + extra)


class Display(unittest.TestCase):
    def test_only_two_staged_files(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            src, dst = base/"Projects"/"example", base/"private"
            (src/"Scripts").mkdir(parents=True)
            inputs = [scripts(fragments()), control(PAGE), control(WINDOW), fixture(), variables()]
            for name, data in zip(INPUTS, inputs):
                (src/name).write_bytes(data)
            stage(src, dst)
            self.assertEqual([(src/n).read_bytes() for n in INPUTS], inputs)
            self.assertEqual({p.relative_to(dst).as_posix() for p in dst.rglob("*") if p.is_file()},
                             {INPUTS[0], INPUTS[3]})
            trend = (dst/INPUTS[3]).read_bytes()
            self.assertEqual(trend, prepare(*inputs[3:]))
            self.assertEqual(len(Trends(trend).run().groups[MAIN].rows), 6)
            result = (dst/INPUTS[0]).read_bytes()
            self.assertEqual(parse_scripts(result)[:-1], parse_scripts(inputs[0])[:-1])
            code = parse_scripts(result)[-1][-1]
            self.assertIn(f"  {WINDOW}.Text:={PAGE}.Text;", code)
            self.assertEqual("\n".join(code).count("\n".join(mode_lines(PAGE))), 1)
            self.assertEqual([line for line in code if "Участие в АВТО:" in line],
                             [line for line in MEMBERSHIP if "Участие в АВТО:" in line])
            with self.assertRaises(ValueError):
                stage(src, dst)
            with self.assertRaises(ValueError):
                stage(src, src.parent/"another")
            with self.assertRaises(ValueError):
                change_console(result, *inputs[1:3])

    def test_fail_closed(self):
        page, window = control(PAGE), control(WINDOW)
        self.assertEqual(heading(control(PAGE, acl=struct.pack("<BIqB", 3, 1, 0, 0)), display.PAGE), PAGE)
        wrong_size = page.replace(struct.pack("<f", 1190.), struct.pack("<f", 250.))
        for incorrect in (page + page, wrong_size, control("name.Text"), control(PAGE, click=5),
                          control("R4LinkText"), control(PAGE, "Давление"), window):
            with self.subTest(incorrect=incorrect[:24]), self.assertRaises(ValueError):
                change_console(scripts(fragments()), incorrect, window)
        for lines in (fragments()[::-1], fragments() + fragments(),
                      fragments() + ["  ProcessTitle.Text := Other;"],
                      [s.replace("StationMode", "WrongTag") for s in fragments()],
                      [s.replace("10,11,12", "10,11,13") for s in fragments()]):
            with self.assertRaises(ValueError):
                change_console(scripts(lines), page, window)

    def test_pascal(self):
        changed = change_console(scripts(fragments()), control(PAGE), control(WINDOW))
        code = parse_scripts(changed)[-1][-1]
        def block(first, end):
            start = code.index(first)
            return "\n".join(code[start:code.index(end, start)+1])

        update = block(mode_lines(PAGE)[0], mode_lines(PAGE)[-1])
        membership = block(MEMBERSHIP[0], MEMBERSHIP[-1])
        mirror = next(line for line in code if line.strip().startswith(WINDOW+".Text:="))
        program = """program Selector;
{$mode delphi}{$H+}{$codepage utf8}
uses {$ifdef unix}cwstring,{$endif}SysUtils;
type LabelText = record Text: string; end;
var ProcessTitle,WndR4Heading: LabelText; I: Integer;
""" + MODE_GROUP + """
procedure Check(Live,MemberGood: Boolean; Mode,M:Int64; const Expected,ExpectedRole: string);
var Role:string;
begin
  Role:='previous';
""" + update + "\n" + membership + "\n" + mirror + """
  if (ProcessTitle.Text<>'Режим работы: '+Expected) or
     (WndR4Heading.Text<>ProcessTitle.Text) or (Role<>ExpectedRole) then Halt(1);
end;
begin
  {$ifdef windows}SetMultiByteConversionCodePage(65001);{$endif}
  for I:=10 to 12 do Check(True,True,I,0,'Автоматический','previous');
  Check(False,True,12,1,'Нет данных','previous');
  Check(True,True,0,1,'Не выбран','Участие в АВТО: да');
  Check(True,True,0,0,'Не выбран','Участие в АВТО: нет');
  Check(True,False,0,1,'Не выбран','Участие в АВТО: ?');
  Check(True,True,0,2,'Не выбран','Участие в АВТО: ?');
  Check(False,True,0,1,'Нет данных','previous');
  for I:=20 to 22 do Check(True,True,I,1,'Ручной','previous');
  Check(True,True,90,1,'Ошибка селектора','previous');
  Check(True,True,91,0,'Неизвестен','previous');
  Check(True,True,-1,1,'Нет данных','previous');
end.
"""
        compiler = fpc()
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder)/"selector.pas"
            src.write_text(program, encoding="utf8")
            cmd = [str(compiler), "-Mdelphi", "-Cr", "-Co",
                   *("-Fu"+str(p) for p in fpc_units(compiler)), str(src)]
            run = subprocess.run(cmd, cwd=folder, capture_output=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            binary = src.with_suffix(".exe" if os.name == "nt" else "")
            subprocess.run([str(binary)], cwd=folder, check=True, timeout=10)


if __name__ == "__main__":
    unittest.main()

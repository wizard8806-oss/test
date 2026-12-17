"""Verify the isolated radio reader. No OPC, real station files or wall-clock waits."""
import sys
import tempfile
import unittest
from pathlib import Path

from prepare_oshsky_copy_trial import export_trial, render_trial
from prepare_oshsky_diagnostics import add_causes, bind_fields
from test_oshsky_diagnostics import reader
from test_oshsky_radio_labels import exercise_reader


def sample():
    return add_causes(bind_fields(reader(), 7), 7)


class CopyTrialTests(unittest.TestCase):
    def test_only_two_private_file_names(self):
        body = render_trial(sample(), 7)
        self.assertIn("CopyFile(GetUserFilesPath + 'trial-radio.txt', "
                      "GetUserFilesPath + 'trial-radio-snapshot.txt', True)", body)
        self.assertIn("TextFileOpen('trial-radio-snapshot.txt', '', fomReset, fcpUTF8)", body)
        self.assertIn("finalization\n  RadioTrialCancel;", body)
        self.assertEqual(body.count("RunDelay("), 1)
        for name in ["ProgramData", "StationProcessUpdate", "RouteFreshStep", "Sleep(", "ProcessWord("]:
            self.assertNotIn(name, body)

    def test_unknown_reader_rejected_before_output(self):
        data = sample()
        with self.assertRaisesRegex(ValueError, "inventory"):
            render_trial(data, 108)
        for old, new in [("radio.txt", "wrong.txt"), ("Сбой копирования", "Другая ошибка")]:
            altered = data.replace(old.encode("utf-16-le"), new.encode("utf-16-le"))
            with self.subTest(old=old), self.assertRaises(ValueError):
                render_trial(altered, 7)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "project/Scripts/Scripts.ssc"
            src.parent.mkdir(parents=True)
            src.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "outside"):
                export_trial(src, src.parent / "trial.pas")
            with self.assertRaisesRegex(ValueError, "cc7d5ce"):
                export_trial(src, root / "trial.pas")
            self.assertEqual(src.read_bytes(), data)
            self.assertEqual(list(root.rglob("*.pas")), [])

    @unittest.skipUnless(sys.platform == "linux", "Free Pascal with Linux stubs")
    def test_native_reader_with_manually_delivered_events(self):
        fields = "OdSignal OdRadioAge OdNetwork OdVoltage OdRadioCode OdRadioState".split()
        variables = ",".join(fields) + """:TControl;
    Scheduled,Cancelled,LastTag:Integer;
    LastID:Cardinal;
"""
        # Reuse the same ID across generations to check both discriminators.
        api = """
function RunDelay(Ms:Cardinal;Tag:Integer):Cardinal;
begin
 if Ms<>250 then raise Exception.Create('wrong delay');
 Inc(Scheduled);LastTag:=Tag;LastID:=81;Result:=LastID;
end;
procedure RemoveDelay(ID:Cardinal);
begin
 if ID<>LastID then raise Exception.Create('wrong cancellation');
 Inc(Cancelled);
end;
"""
        helpers = "procedure StationRadioUpdate;begin RadioTrialTick(False);end;"
        checks = "\n".join(f"{name}:=TControl.Create;" for name in fields) + """
 RadioTrialTick(True);Check((Copies=1) and (Opens=1) and (Scheduled=0));
 FailCopy:=True;RadioTrialTick(False);Hidden;Check(Scheduled=0);
 RadioTrialTick(True);Hidden;Check((Copies=3) and (Opens=1) and (Scheduled=1));
 Check(OdRadioState.Text='Сбой копирования');Check(OdSignal.Text='—');
 Check(not RadioTrialDelay(LastID+1,LastTag));Check(not RadioTrialDelay(LastID,LastTag+1));
 Check(Copies=3);FailCopy:=False;Lines[7]:='24';
 Check(RadioTrialDelay(LastID,LastTag));Check(OdSignal.Text='24');
 Check(not RadioTrialDelay(LastID,LastTag));Check((Copies=4) and (Opens=2));

 FailCopy:=True;RadioTrialTick(True);Check(RadioTrialDelay(LastID,LastTag));Hidden;
 Check((Scheduled=2) and (Copies=6) and (Opens=2));
 Check(not RadioTrialDelay(LastID,LastTag));
 RadioTrialTick(True);RadioTrialTick(True);Check((Scheduled=4) and (Cancelled=1));
 Check(not RadioTrialDelay(LastID,LastTag-1));Check(Copies=8);
 FailCopy:=False;RadioTrialTick(False);Check(Cancelled=2);
 Check(not RadioTrialDelay(LastID,LastTag));Check(Copies=9);

 FailOpen:=True;RadioTrialTick(True);Check(OdRadioState.Text='Сбой открытия');
 FailOpen:=False;Lines[0]:='bad';RadioTrialTick(True);Hidden;
 Lines[0]:='ARADIO1';Lines[6]:='2';RadioTrialTick(True);Check(OdRadioState.Text='Нет ответа');
 Lines[6]:='0';Inc(FakeUnix,16);RadioTrialTick(True);Check(OdRadioState.Text='Проба устарела');
 Check(Scheduled=4);Dec(FakeUnix);FailCopy:=True;RadioTrialTick(True);Inc(FakeUnix);
 FailCopy:=False;Check(RadioTrialDelay(LastID,LastTag));Hidden;
 Check(OdRadioState.Text='Проба устарела');Check(Scheduled=5);
 FailCopy:=True;RadioTrialTick(True);FailCopy:=False;FailOpen:=True;
 Check(RadioTrialDelay(LastID,LastTag));Check(OdRadioState.Text='Сбой открытия');
 Check(Scheduled=6);FailOpen:=False;
 FailCopy:=True;RadioTrialTick(True);RadioTrialCancel;RadioTrialCancel;
 Check(Cancelled=3);Check(not RadioTrialDelay(LastID,LastTag));
 FailCopy:=False;Lines[4]:=IntToStr(FakeUnix);Lines[5]:=Lines[4];RadioTrialTick(True);
 Check(OdRadioState.Text='Есть показания');Check(Scheduled=7);
 Opens:=0;Closes:=0;
"""
        result = exercise_reader(render_trial(sample(), 7), variables, checks, helpers, api, "trial-")
        self.assertIn("PASS radio labels", result)


if __name__ == "__main__":
    unittest.main()

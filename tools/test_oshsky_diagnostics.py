"""Check the native display bindings offline with a public 2.6.15 fixture."""
import sys
import unittest

from patch_oshsky_scada_radio_reader import parse_scripts, patch
from prepare_oshsky_diagnostics import VIEW, add_causes, bind_fields, prepare
from prepare_oshsky_radio_labels import label_errors
from test_oshsky_radio_labels import FIXTURE, exercise_pascal


def reader():
    return label_errors(patch(FIXTURE.read_bytes()), 7)


def run_display_tests(data, checks):
    fields = "OdSignal OdRadioAge OdNetwork OdVoltage OdRadioCode OdRadioState".split()
    variables = "    " + ",".join(fields) + ": TControl;\n"
    init = "\n".join(f"{name}:=TControl.Create;" for name in fields)
    history = VIEW.with_name("ChannelHistory.pas").read_text(encoding="utf-8")
    return exercise_pascal(data, variables, init + "\n" + checks, history)


class DisplayTests(unittest.TestCase):
    def test_only_the_reader_changes(self):
        before = reader()
        after = bind_fields(before, 7)
        self.check_reader_change(before, after)
        self.check_reader_change(after, add_causes(after, 7))

    def check_reader_change(self, before, after):
        pairs = list(zip(parse_scripts(before), parse_scripts(after)))
        self.assertEqual([a[1] for a, b in pairs if a != b], ["StationRadioDiagnostics"])
        for a, b in pairs:
            self.assertEqual(a[:3], b[:3])
            for call in ("CopyFile(", "TextFileOpen(", "TextFileReadLn", "TextFileClose",
                         "RouteFreshStep(", "ProcessWord(", "Exit;"):
                self.assertEqual("\n".join(a[3]).count(call), "\n".join(b[3]).count(call))

    def test_wrong_input_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "TEST_RO"):
            prepare(reader())
        with self.assertRaisesRegex(ValueError, "inventory"):
            bind_fields(reader(), 107)
        with self.assertRaisesRegex(ValueError, "Unexpected reader"):
            bind_fields(patch(FIXTURE.read_bytes()), 7)
        with self.assertRaisesRegex(ValueError, "already present"):
            bind_fields(bind_fields(reader(), 7), 7)

    def test_causes_require_the_existing_display(self):
        with self.assertRaisesRegex(ValueError, "ebb8482"):
            prepare(bind_fields(reader(), 7), causes=True)
        with self.assertRaisesRegex(ValueError, "OdClearRadio"):
            add_causes(reader(), 7)
        ready = bind_fields(reader(), 7)
        with self.assertRaisesRegex(ValueError, "exit"):
            add_causes(add_causes(ready, 7), 7)
        with self.assertRaisesRegex(ValueError, "age check"):
            add_causes(ready.replace("PulseAge > 20".encode("utf-16-le"),
                                     "PulseAge > 22".encode("utf-16-le")), 7)

    @unittest.skipUnless(sys.platform == "linux", "Free Pascal with Linux stubs")
    def test_publication_service_and_recovery_history(self):
        data = add_causes(bind_fields(reader(), 7), 7)
        checks = """
 Inc(FakeUnix,20);Tick;Check(OdRadioState.Text='Проба устарела');
 Inc(FakeUnix);Tick;Check(OdRadioState.Text='Нет обновлений');
 Check(Pos('более 20 с',DiagRadioNote.Text)>0);
 OdRemember('A','fresh',OdRadioState.Text,'Обновляется',OdRadioState.Text,False);
 Lines[6]:='2';Tick;Check(OdRadioState.Text='Нет обновлений');
 Check(Pos('Последний результат',DiagRadioNote.Text)>0);
 OdRemember('A2','fresh',OdRadioState.Text,'Обновляется',OdRadioState.Text,False);
 Check(OdHistoryCount=1);
 Lines[4]:=IntToStr(FakeUnix-20);Tick;Check(OdRadioState.Text='Нет ответа');
 Check(Pos('Модем не ответил',DiagRadioNote.Text)>0);
 Check(OdRadioAge.Text='—');Check(OdSignal.Text='—');Check(OdNetwork.Text='—');
 Check(OdVoltage.Text='—');Check(OdRadioCode.Text='CSQ —');
 OdRemember('B','fresh',OdRadioState.Text,'Обновляется',OdRadioState.Text,False);
 Lines[4]:=IntToStr(FakeUnix);Lines[5]:=Lines[4];Lines[6]:='0';Tick;
 Check(OdRadioState.Text='Есть показания');Check(OdSignal.Text='20');
 OdRemember('C','fresh',OdRadioState.Text,'Обновляется',OdRadioState.Text,False);
 Check(OdHistoryCount=3);Check(OdRadioEvents[0]='Нет обновлений');
 Check(OdRadioEvents[1]='Нет ответа');Check(OdRadioEvents[2]='Есть показания');
 Lines[6]:='1';Tick;Check(OdRadioState.Text='Нет доступа');
 Lines[6]:='3';Tick;Check(OdRadioState.Text='Ошибка ответа');
 Lines[6]:='4';Tick;Check(OdRadioState.Text='Порт недоступен');
 Lines[6]:='5';Tick;Check(OdRadioState.Text='Опрос остановлен');
 Lines[6]:='6';Tick;Check(OdRadioState.Text='Нет показаний');
 Lines[6]:='2';Lines[4]:=IntToStr(FakeUnix+3);Tick;Check(OdRadioState.Text='Нет показаний');
 Lines[4]:=IntToStr(FakeUnix);Lines[6]:='0';Tick;Check(OdSignal.Text='20');
 Opens:=0;Closes:=0;FailCopy:=True;Tick;Tick;
 Check(Opens=0);Check(OdRadioState.Text='Сбой копирования');Check(OdSignal.Text='—');
 FailCopy:=False;FailOpen:=True;Tick;Check(OdRadioState.Text='Сбой открытия');
 Check((Opens=1) and (Closes=0));FailOpen:=False;Inc(FakeUnix,16);Tick;
 Check(OdRadioState.Text='Проба устарела');Check(OdSignal.Text='—');
 Lines[4]:=IntToStr(FakeUnix);Lines[5]:=Lines[4];Lines[7]:='23';Tick;
 Check(OdSignal.Text='23');Check(OdRadioState.Text='Есть показания');
 Opens:=0;Closes:=0;
"""
        self.assertIn("PASS radio labels", run_display_tests(data, checks))

    @unittest.skipUnless(sys.platform == "linux", "Free Pascal with Linux stubs")
    def test_timer_data_and_recovery(self):
        checks = """
 DefaultFormatSettings.DecimalSeparator:=',';
 Lines[7]:='21';Lines[9]:='11837';FakeUnix:=1700000008;
 Tick; Check(OdSignal.Text='21');Check(OdNetwork.Text='4G');Check(OdVoltage.Text='11,837 В');
 Check(OdRadioAge.Text='8 с назад');Check(OdRadioState.Text='Есть показания');
 Check(OdRadioCode.Text='CSQ 21 / RAT 2');
 Lines[7]:='99';Tick;Check(OdSignal.Text='—');Check(OdRadioState.Text='Уровень неизвестен');
 Check(OdRadioCode.Text='CSQ 99 / RAT 2');Check(OdNetwork.Text='4G');Check(OdVoltage.Text='11,837 В');
 Lines[7]:='0';Tick;Check(OdSignal.Text='0');Check(OdRadioState.Text='Слабый сигнал');
 Lines[7]:='32';Tick;Check(OdSignal.Text='32');Check(OdRadioState.Text='Есть показания');
 Lines[8]:='7';Tick;Check(OdNetwork.Text='—');Check(OdSignal.Text='32');
 Lines[7]:='33';Tick;Check(OdSignal.Text='—');Check(OdRadioState.Text='Нет показаний');
 Lines[7]:='21';Lines[8]:='2';Tick;FailCopy:=True;Tick;
 Check(OdRadioState.Text='Сбой копирования');Check(OdRadioAge.Text='—');Check(OdSignal.Text='—');
 Check(OdNetwork.Text='—');Check(OdVoltage.Text='—');Check(OdRadioCode.Text='CSQ —');
 FailCopy:=False;FailOpen:=True;Tick;Check(OdRadioState.Text='Сбой открытия');
 FailOpen:=False;FakeUnix:=1700000015;Tick;Check(OdSignal.Text='21');
 Inc(FakeUnix);Tick;Check(OdRadioState.Text='Проба устарела');Check(OdSignal.Text='—');
 Lines[5]:='0';Tick;Check(OdRadioState.Text='Нет показаний');
 Lines[5]:=Lines[4];FakeUnix:=1700000000;Tick;Check(OdSignal.Text='21');
 Lines[6]:='2';Tick;Check(OdRadioState.Text='Нет показаний');Check(OdSignal.Text='—');
 Lines[6]:='0';Opens:=0;Closes:=0;
"""
        checks += """
 Check(OdHistoryCount=0);
 OdRemember('21','fresh','ok','3 с','9 с',False);
 OdRemember('22','fresh','ok','4 с','10 с',False);
 Check(OdHistoryCount=1);Check(OdPlcEvents[0]='3 с');
 OdRemember('24','fresh','copy','6 с','Сбой копирования',False);
 OdRemember('37','fresh','stale','2 с','Проба устарела',True);
 OdRemember('41','late','copy','> 15 с','Сбой копирования',False);
 OdRemember('42','late','ok','> 15 с','8 с',False);
 OdRemember('45','fresh','ok','0 с','12 с',False);
 Check(OdHistoryCount=6);Check(OdTimes[2]='37 *');
 Check(OdPlcEvents[4]='> 15 с');Check(OdRadioEvents[4]='8 с');
 OdRemember('58','fresh','ok','0 с','3 с',True);
 Check(OdHistoryCount=6);Check(OdTimes[0]='24');Check(OdRadioEvents[0]='Сбой копирования');
 Check(OdTimes[5]='58 *');Check(OdPlcEvents[5]='0 с');
"""
        result = run_display_tests(bind_fields(reader(), 7), checks)
        self.assertIn("PASS radio labels", result)


if __name__ == "__main__":
    unittest.main()

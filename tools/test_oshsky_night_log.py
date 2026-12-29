import csv
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import oshsky_night_log as night
from oshsky_modbus_readonly import crc16

NOW = datetime(2026, 12, 25, 0, 12, 0)


def frames(start, words, at=NOW, delay=0.3):
    def line(ts, direction, data):
        data += crc16(data).to_bytes(2, "little")
        stamp = ts.strftime(night.FORMAT)[:-3]
        return f'[{stamp}] TRA : codex::Device1:(local) {direction}: [{len(data):04d}] {data.hex(" ")}\r\n'.encode()
    def u16(n):
        return n.to_bytes(2, "big")
    tx = b"\1\3" + u16(start) + u16(len(words))
    rx = bytes([1, 3, len(words) * 2]) + b"".join(map(u16, words))
    return line(at-timedelta(seconds=delay), "Tx", tx) + line(at, "Rx", rx)


class NightLog(unittest.TestCase):
    def setUp(self):
        self.station, self.hours = StringIO(), StringIO()
        self.log = night.Capture(self.station, self.hours)

    def rows(self, output):
        return list(csv.reader(StringIO(output.getvalue()), delimiter=";"))[1:]

    def test_screenshot_and_split_runtime(self):
        counters = [14130, 13712, 13462, 12]
        burst = frames(2180, [0]*20+[14130, 0, 13712, 0, 13462, 0])
        tail = frames(2206, [12, 0], NOW + timedelta(seconds=1))
        self.assertEqual(self.log.append(burst + tail, NOW), 3)
        self.assertEqual(self.log.append(burst + tail, NOW+timedelta(seconds=1)), 1)
        self.assertEqual(self.log.append(tail, NOW+timedelta(seconds=1)), 0)
        rows = self.rows(self.hours)
        self.assertEqual([int(x[2]) for x in rows], counters)
        self.assertEqual([x[3:] for x in rows[2:]], [["224","22"], ["0","12"]])
        self.assertEqual(divmod(max(counters)-min(counters),60), (235,18))
        self.assertEqual([round(c*65536/60,1) for c in counters[2:]], [14704093.9,13107.2])
        self.assertEqual(round((max(counters)-min(counters))*65536/60,1),15420620.8)
        self.assertEqual(list(night.samples({2200:8,2201:1})), [("RUN",[1,65544])])
        self.assertFalse(list(night.samples({2201:7,2202:8})))

    def test_crc_length_error_gap_and_partial(self):
        pair = frames(2360, [250])
        tx, rx = pair.splitlines(keepends=True)
        for invalid in (tx+rx[:-1], pair.replace(b"00 fa",b"00 fb"), rx,
                        tx+b" ERR : codex: timeout\r\n"+rx, tx+b"codex: Tx: BAD\n"+rx,
                        tx+frames(2360,[250,2]).splitlines(keepends=True)[1],
                        pair.replace(b"0007",b"0006"), frames(2360,[250],delay=13)):
            self.assertFalse(list(night.replies(invalid)))
        self.assertEqual(self.log.append(pair, NOW), 1)
        self.assertEqual(self.rows(self.station)[0][3], "2,5")

    def test_fields_missing_are_not_zero(self):
        drives = [0,350,0,300, 0,0,0,0, 10,27401, 0,1,2,0]
        self.log.append(frames(2500,drives)+frames(2300,[10,0,190,1,2,0,2])
                        +frames(2132, [0]*8+[1440]+[0]*9+[1,420]), NOW)
        a,b,c = self.rows(self.station)
        self.assertEqual(a[4:8], ["","35,0","0,0",""])
        self.assertEqual(b[2:4], ["1,9",""])
        self.assertEqual(b[12:15], ["2","2","1"])
        self.assertEqual(c[17:20], ["420","1440","1"])
        self.assertIsNone(dict(night.samples({2302:100,2303:0}))["Станция"][2])
        drives[9] = 0
        self.assertNotIn(5,dict(night.samples(dict(enumerate(drives,2500))))["Приводы"])

    def test_midnight_and_end(self):
        for at in (night.START - timedelta(seconds=1),night.START, night.END):
            self.log.append(frames(2840,[1], at),night.END)
        self.assertEqual(len(self.rows(self.station)), 2)

    @patch("oshsky_night_log.datetime", wraps=datetime)
    def test_closed_by_stop_preserves_log_and_refuses_repeat(self, clock):
        clock.now.return_value = NOW
        clock.min = datetime.min
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        log, folder = root/"Server.log",root/"data"
        data = frames(2204,[13462,0,12,0])+frames(2360,[250])
        log.write_bytes(data)
        with patch.object(night, "shared_tail", Path.read_bytes), patch.object(
                night.time,"sleep",side_effect=lambda _: (folder/"STOP").touch()):
            night.run(log,folder)
            with self.assertRaises(SystemExit):
                night.run(log,folder)
        self.assertEqual(log.read_bytes(),data)
        self.assertIn("13462;224;22",(folder/"Hours.csv").read_text(encoding="utf-8-sig"))
        self.assertIn("2,5",(folder/"Station.csv").read_text(encoding="utf-8-sig"))


class MorningLog(unittest.TestCase):
    def setUp(self):
        self.at = night.END + timedelta(minutes=1)
        self.stream = StringIO()
        self.link = night.Link(self.stream)

    def rows(self):
        return list(csv.reader(StringIO(self.stream.getvalue()), delimiter=";"))[1:]

    def test_link_overlap_same_millisecond_and_redaction(self):
        pair = frames(2360, [250], self.at)
        stamp = self.at.strftime(night.FORMAT)[:-3]
        error = f"[{stamp}] ERR : codex::Device1: private detail\r\n".encode()
        self.link.append(pair+error, self.at)
        self.link.append(pair+error*2, self.at)
        self.link.append(pair+error*2, self.at)
        self.assertEqual([r[1:] for r in self.rows()],
                         [["Tx", "8", "OK"], ["Rx", "7", "OK"],
                          ["ERR", "", ""], ["ERR", "", ""]])
        self.assertNotIn("private", self.stream.getvalue())
        self.assertNotIn("codex", self.stream.getvalue())

    def test_corrupt_frame_is_diagnostic_only(self):
        bad = frames(2360, [250], self.at).replace(b"00 fa", b"00 fb")
        self.link.append(bad, self.at)
        self.assertEqual(self.rows()[-1][1:], ["Rx", "7", "INVALID"])
        self.assertEqual(list(night.replies(bad)), [])

    def test_link_excludes_other_sites_unfinished_and_future_rows(self):
        pair = frames(2840, [8], self.at)
        self.link.append(pair.replace(b"codex:", b"other:"), self.at)
        self.link.append(pair[:-2], self.at)
        self.link.append(pair, self.at-timedelta(milliseconds=5))
        self.assertEqual([r[1] for r in self.rows()], ["Tx"])
        self.link.append(pair, self.at)
        self.assertEqual([r[1] for r in self.rows()], ["Tx", "Rx"])

    def test_morning_is_disjoint_with_night_and_excludes_noon(self):
        begin, end = night.END, night.NOON
        capture = night.Capture(StringIO(), StringIO(), begin, end)
        data = b"".join(frames(2840, [n], t, delay=0) for n,t in enumerate((
            begin-timedelta(milliseconds=1), begin, end-timedelta(milliseconds=1), end)))
        self.assertEqual(capture.append(data, end), 2)
        self.link.append(data, end)
        self.assertEqual([r[0][11:] for r in self.rows()],
                         ["08:00:00.000"]*2 + ["11:59:59.999"]*2)

    @patch("oshsky_night_log.datetime", wraps=datetime)
    def test_new_folder_growth_rotation_stop_and_no_overwrite(self, clock):
        clock.now.return_value = self.at
        clock.min = datetime.min
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        log, folder = root/"Server.log", root/"morning"
        after = self.at+timedelta(seconds=16)
        first = frames(2200,[1234,0],self.at)
        second = frames(2360,[250],after)
        old = root/"night"
        old.write_bytes(b"earlier")

        def sleep(_):
            if clock.now.return_value == after:
                (folder/"STOP").touch()
            clock.now.return_value += timedelta(seconds=8)

        with patch.object(night, "shared_tail", side_effect=[first, OSError(), second, second]), \
             patch.object(night.time, "sleep", side_effect=sleep):
            night.run(log, folder, morning=True)
            with self.assertRaisesRegex(SystemExit, "уже существует"):
                night.run(log, folder, morning=True)
        self.assertEqual(old.read_bytes(), b"earlier")
        for name, count in (("Station", 1), ("Hours", 1), ("Link", 4)):
            rows = (folder/(name+".csv")).read_text(encoding="utf-8-sig").splitlines()
            self.assertEqual(len(rows), count+1)

    @patch("oshsky_night_log.datetime", wraps=datetime)
    def test_morning_requires_time_and_live_input(self, clock):
        path = Path("unused")
        with patch.object(night, "shared_tail") as read:
            for at in (night.END-timedelta(seconds=1), night.NOON):
                clock.now.return_value = at
                with self.assertRaisesRegex(SystemExit, "Вне интервала"):
                    night.run(path, path, morning=True)
            read.assert_not_called()
            clock.now.return_value = self.at
            read.return_value = frames(2840, [5], night.END)
            with self.assertRaisesRegex(SystemExit, "Нет свежих"):
                night.run(path, path, morning=True)


def modem(epoch, sampled=None, state=0, *, signal=31):
    fields = (0, -1, -1, -1) if state else (epoch if sampled is None else sampled, signal, 2, 11679)
    data = ["ARADIO1", "SERVICE", "abcd"*8, 22, epoch, fields[0], state, *fields[1:]]
    return ("\n".join(map(str, data))+"\n").encode("ascii")


class SecondNight(unittest.TestCase):
    def test_service_uses_publication_and_measurement_time(self):
        ok = modem(1000, 995)
        self.assertEqual(night.radio_sample(ok,1010), ("OK",22,1000,995,0,31,2,11679))
        self.assertEqual(night.radio_sample(ok,1011)[0], "STALE_SAMPLE")
        self.assertEqual(night.radio_sample(modem(1000,signal=99),1000)[5],99)
        for state in range(1,6):
            error = modem(1000,state=state)
            self.assertEqual(night.radio_sample(error,1020),("ERROR",22,1000,"",state,"","",""))
            self.assertEqual(night.radio_sample(error,1021)[0],"STALE_PUBLICATION")
        self.assertEqual(night.radio_sample(ok,1021)[-3:], ("","",""))
        self.assertEqual(night.radio_sample(None,1000)[0],"UNREADABLE")
        for raw in (ok[:-1], ok+b"secret\n", ok.replace(b"SERVICE",b"USB"),
                    modem(1003), modem(1000,1001), modem(1000,signal=33), b"", b"=x"):
            self.assertEqual(night.radio_sample(raw,1000),("INVALID",)+("",)*7)

    def test_mode_is_from_same_frame_and_does_not_imply_a_run(self):
        start, end = night.SECOND_START, night.SECOND_END
        station, hours = StringIO(), StringIO()
        session = night.Capture(station, hours, start, end, mode=True)
        self.assertEqual(session.append(
            frames(2300,[0,0,28,1,0,0,0],start) +
            frames(2302,[27,1,1,0,1],start+timedelta(seconds=6)) +
            frames(2300,[12],start+timedelta(seconds=7)) +
            frames(2300,[90],end), end),3)
        rows = list(csv.reader(StringIO(station.getvalue()),delimiter=";"))
        self.assertEqual([r[-1] for r in rows],["Режим ПЛК","0","","12"])
        self.assertEqual([r[13] for r in rows[1:]],["0","1",""])

    @patch("oshsky_night_log.datetime", wraps=datetime)
    def test_midnight_rotation_no_backfill_and_no_false_radio_success(self,clock):
        start = night.SECOND_START.replace(hour=23,minute=59,second=54)
        clock.now.return_value, clock.min = start, datetime.min
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        log, radio, dest = base/"Server.log", base/"radio.txt", base/"night2"
        past = frames(2300,[90],start-timedelta(seconds=3))
        data = past+frames(2300,[0],start+timedelta(seconds=2))
        def read(path):
            elapsed = (clock.now.return_value-start).total_seconds()
            if path==radio:
                if elapsed==4:
                    raise PermissionError()
                return modem(int(clock.now.return_value.timestamp()), state=2 if elapsed==10 else 0)
            self.assertEqual(path,log)
            if elapsed==8:
                raise OSError()
            return past if not elapsed else data
        def sleep(seconds):
            self.assertEqual(seconds,2)
            clock.now.return_value += timedelta(seconds=seconds)
            if (clock.now.return_value-start).total_seconds()>=18:
                (dest/"STOP").touch()
        with patch.object(night,"shared_tail",side_effect=read),patch.object(night.time,"sleep",sleep):
            night.run(log,dest,radio=radio)
            with self.assertRaisesRegex(SystemExit, "уже существует"):
                night.run(log,dest,radio=radio)
        def saved(name):
            text = (dest/name).read_text(encoding="utf-8-sig")
            self.assertNotIn("abcd",text)
            return list(csv.reader(text.splitlines(),delimiter=";"))[1:]
        self.assertEqual([r[-1] for r in saved("Station.csv")],["0"])
        self.assertEqual([r[1] for r in saved("Link.csv")],["Tx","Rx"])
        service = saved("Service.csv")
        self.assertEqual(len(service),9)
        self.assertEqual([r[1] for r in service if r[1]],["READ","UNREADABLE","READ"])
        self.assertEqual(service[2][2],"UNREADABLE")
        self.assertEqual(service[4][2],"OK")
        self.assertEqual(service[5][2],"ERROR")
        self.assertTrue(service[-1][0].startswith("2026-12-26"))

    @patch("oshsky_night_log.datetime", wraps=datetime)
    def test_outside_second_window_no_reads(self,clock):
        with patch.object(night,"shared_tail") as read:
            for now in (night.SECOND_START-timedelta(seconds=1), night.SECOND_END):
                clock.now.return_value = now
                with self.assertRaisesRegex(SystemExit, "Вне интервала"):
                    night.run(Path("unused"),Path("unused"),radio=Path("radio"))
            read.assert_not_called()


class Comparison(unittest.TestCase):
    def test_retry_intervals_first_error_and_zero_are_not_duplicated(self):
        start = night.COMPARE_START
        output = StringIO()
        link = night.Link(StringIO(), start, night.COMPARE_END, night.Recovery(output, "kut"))

        def at(ms):
            return start + timedelta(milliseconds=ms)

        def row(ms, text):
            return ("[" + at(ms).strftime(night.FORMAT)[:-3] + "] " + text + "\n").encode()

        def tx(ms):
            return frames(2840, [4], at(ms), delay=0).splitlines(keepends=True)[0]

        err = "ERR : codex::Device1: private detail"
        rx = "TRA : codex::Device1: Rx: "
        data = tx(0) + row(170, rx + "[0001] 00") + row(1290, err) + row(1291, err) + tx(1300)
        link.append(data, at(1300))
        data += row(1430, rx + "[0001] b9") + row(4500, err) + tx(4530)
        data += row(4650, rx + "[0002] 00") + row(14900, err) + tx(14950)
        link.append(data, at(14950))
        link.append(data, at(14950))
        rows = list(csv.reader(StringIO(output.getvalue()), delimiter=";"))
        self.assertEqual([r[2] for r in rows[::2]], ["single_zero", "single_nonzero", "single_unknown"])
        self.assertEqual([r[2:] for r in rows[1::2]],
                         [["next_tx", "1300", "10", "1"], ["next_tx", "3230", "30", "3"],
                          ["next_tx", "10420", "50", "10"]])
        self.assertNotIn("private", output.getvalue())
        self.assertNotIn("b9", output.getvalue())

    @patch("oshsky_night_log.datetime", wraps=datetime)
    def test_overlap_near_midnight_separate_branches_and_stop(self, clock):
        now = datetime(2026, 12, 29, 0, 1)
        clock.min = datetime.min
        clock.now.return_value = now
        for enc in ("cp1251", "utf-8"):
            with self.subTest(enc=enc), tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "new"
                log, radio = Path(tmp) / "source", Path(tmp) / "service"
                def frame(stamp, n):
                    return frames(2840, [n], stamp)
                raw = frame(now - timedelta(seconds=121), 111)
                raw += frame(now - timedelta(seconds=80), 112)
                raw += frame(now - timedelta(seconds=10), 212).replace(b"codex:", "Стенд:".encode(enc))
                raw += frame(now, 113)
                def stop(_):
                    (dest / "STOP").touch()
                with patch.object(night, "shared_tail", side_effect=lambda path: raw if path == log else None), \
                        patch.object(night.time, "sleep", side_effect=stop):
                    night.run(log, dest, radio=radio, compare=True)
                    with self.assertRaises(SystemExit):
                        night.run(log, dest, radio=radio, compare=True)
                def read(name):
                    with (dest / (name + ".csv")).open(encoding="utf-8-sig") as f:
                        return list(csv.DictReader(f, delimiter=";"))
                self.assertEqual([r["PLC"] for r in read("Pump2")], ["112", "113"])
                self.assertEqual([r["PLC"] for r in read("Bench")], ["212"])
                self.assertEqual(len(read("BenchLink")), 2)
                self.assertFalse(read("Recovery"))

    @patch("oshsky_night_log.datetime", wraps=datetime)
    def test_compare_limits_and_no_start_after_deadline(self, clock):
        for now in [night.COMPARE_START - timedelta(seconds=1), night.COMPARE_END]:
            clock.now.return_value = now
            with patch.object(night, "shared_tail") as read, self.assertRaises(SystemExit):
                night.run(Path("unused"), Path("unused"), radio=Path("service"), compare=True)
            read.assert_not_called()

    @patch("oshsky_night_log.datetime", wraps=datetime)
    def test_day29_separate_window_and_deadline(self, clock):
        clock.min = datetime.min
        args = dict(radio=Path("service"), compare=True, day29=True)
        with tempfile.TemporaryDirectory() as tmp:
            log, dest = Path(tmp) / "log", Path(tmp) / "day"
            for invalid in (night.COMPARE_END - timedelta(seconds=1), night.DAY29_END):
                clock.now.return_value = invalid
                with patch.object(night, "shared_tail") as read, self.assertRaises(SystemExit):
                    night.run(log, dest, **args)
                read.assert_not_called()
            now = night.DAY29_END - timedelta(seconds=1)
            clock.now.return_value = now
            raw = frames(2840, [10], now - timedelta(minutes=3)) + frames(2840, [11], now)
            raw += frames(2840, [22], now).replace(b"codex:", "Стенд:".encode())
            def finish(_):
                clock.now.return_value = night.DAY29_END
            with patch.object(night, "shared_tail", side_effect=lambda p: raw if p == log else None), \
                    patch.object(night.time, "sleep", side_effect=finish):
                night.run(log, dest, **args)
                clock.now.return_value = now
                with self.assertRaises(SystemExit):
                    night.run(log, dest, **args)
            for name, n in (("Pump2", "11"), ("Bench", "22")):
                with (dest / (name + ".csv")).open(encoding="utf-8-sig") as f:
                    self.assertEqual([r["PLC"] for r in csv.DictReader(f, delimiter=";")], [n])


if __name__=="__main__":
    unittest.main()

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


if __name__=="__main__":
    unittest.main()

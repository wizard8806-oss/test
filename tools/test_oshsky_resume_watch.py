import contextlib
import csv
import hashlib
import io
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import oshsky_resume_watch as monitor
import oshsky_resume_summary as report
from oshsky_link_windows import HEADERS
import oshsky_night_log as logs
import oshsky_pair_tcp_watch as tcp
from test_oshsky_night_log import frames
from test_oshsky_pair_tcp_watch import table, pair, EP, KUT


class Resume(unittest.TestCase):
    def test_report_groups_and_does_not_change_recording(self):
        at = datetime(2026, 12, 29, 17, 15)
        def t(sec):
            return at + timedelta(seconds=sec)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name, fields in HEADERS.items():
                with (folder / (name+".csv")).open("w", encoding="utf-8-sig", newline="") as stream:
                    out = csv.DictWriter(stream, fieldnames=fields, delimiter=";")
                    out.writeheader()
                    if name == "Pump2":
                        for i, v, q in [(0, 0, 1), (15, 0, 1), (35, 3000, 2), (60, 3100, 2)]:
                            out.writerow(dict(Time=t(i), Hz2=v, Q2=q, Version=27401))
                            out.writerow(dict(Time=t(i+1), PLC=i+1))
                        stream.write("2026-12")
                    if name == "Bench":
                        for i in (4, 21, 28, 40):
                            out.writerow(dict(Time=t(i), PLC=i))
                    if name == "Recovery":
                        out.writerow(dict(Time=t(18), Branch="kut", Event="single_zero"))
            before = {p.name: p.read_bytes() for p in folder.iterdir()}
            with contextlib.redirect_stdout(io.StringIO()) as log:
                report.show(folder)
            result = log.getvalue()
            self.assertIn("интервалов 3", result)
            self.assertIn("20.00 с · ПЧ2 смена · внутри 2 отсч. Стенда · байт 00 × 1", result)
            self.assertIn("25.00 с · ПЧ2 выше 0 Гц", result)
            self.assertIn("дольше 15 с 1 из 3", result)
            self.assertIn("Стенд · отдельных нулевых байтов 0", result)
            self.assertEqual(before, {p.name: p.read_bytes() for p in folder.iterdir()})

    def test_saved_module_bytes(self):
        for file, expected in monitor.MODULES.items():
            raw = (monitor.ROOT / file).read_bytes().replace(b"\r\n", b"\n")
            self.assertEqual(hashlib.sha256(raw).hexdigest(), expected)

    def test_ignore_buffered_repeats_and_partial_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Bench.csv"
            path.write_bytes(b"Time;PLC\n2026-12-29 16:50:00;21\n2026-12-29 17:00:01;22\n"
                             b"2026-12-29 17:00:12;22\n2026-12-29 17:00:15;23")
            now = datetime(2026, 12, 29, 17, 0, 16)
            first = monitor.counters(path, 1, monitor.START, now)
            self.assertEqual(first, [(now-timedelta(seconds=15), 22)])
            self.assertIn("пауза", monitor.describe(first, now))
            with path.open("ab") as out:
                out.write(b"\r\n")
            self.assertIn("идёт", monitor.describe(monitor.counters(path, 1, monitor.START, now), now))

    def test_record_once_in_a_new_directory(self):
        at = datetime(2026, 12, 29, 17, 15)
        def data(_):
            batch = b"".join(frames(2840, [v], at + timedelta(seconds=v)) for v in (1, 2))
            return batch + batch.replace(b"codex:", "Стенд:".encode("cp1251"))
        def stop(_):
            (base / tcp.DAY / "STOP").touch()
        with tempfile.TemporaryDirectory() as tmp, patch.object(monitor, "datetime") as clock, \
                patch.object(logs, "datetime") as wall, patch.object(logs, "shared_tail", data), \
                patch.object(tcp, "snapshot", return_value=table(*pair(KUT, EP))), \
                patch.object(logs.time, "sleep", side_effect=stop):
            parent = Path(tmp)
            base = parent / monitor.DIRECTORY
            old = parent / tcp.DAY
            old.mkdir()
            (old / "STOP").write_text("kept")
            clock.now.return_value = at
            clock.fromisoformat = datetime.fromisoformat
            wall.now.return_value = at + timedelta(seconds=5)
            wall.strptime = datetime.strptime
            wall.min = datetime.min
            monitor.observe(logs, tcp, parent, parent)
            for name, col in (("Station", 15), ("Bench", 1)):
                rows = monitor.counters(base / tcp.DAY / (name + ".csv"), col, at, wall.now())
                self.assertEqual([x[1] for x in rows], [1, 2])
            with contextlib.redirect_stdout(io.StringIO()) as output:
                report.show(base / tcp.DAY)
            self.assertIn("интервалов 1", output.getvalue())
            self.assertIn("Стенд · 17:15:01 — 17:15:02", output.getvalue())
            self.assertEqual((old / "STOP").read_text(), "kept")
            with self.assertRaises(FileExistsError):
                monitor.observe(logs, tcp, parent, parent)
            clock.now.return_value = monitor.END
            with self.assertRaises(SystemExit):
                monitor.observe(logs, tcp, parent, parent)

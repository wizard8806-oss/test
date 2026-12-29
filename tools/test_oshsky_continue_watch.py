"""Overnight rollover and hard cutoff with synthetic logs and a fake TCP table."""
import contextlib
from datetime import datetime, timedelta
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import oshsky_continue_watch as launcher
from oshsky_continue_watch import Night
import oshsky_night_log as log
import oshsky_pair_tcp_watch as tcp
import oshsky_resume_watch as monitor
import oshsky_shadow_watch as shadow
from test_oshsky_night_log import frames
from test_oshsky_pair_tcp_watch import table, pair, EP, KUT
from test_oshsky_trace_check import TX, ZERO, RX


class Continuation(unittest.TestCase):
    def test_sources_and_bounds(self):
        for name, expected in launcher.MODULES.items():
            data = (launcher.ROOT / name).read_bytes().replace(b"\r\n", b"\n")
            self.assertEqual(hashlib.sha256(data).hexdigest(), expected)
        self.assertEqual(Night.start, monitor.END)
        self.assertEqual(Night.end - Night.start, timedelta(hours=10))
        for at in (Night.start - timedelta(seconds=1), Night.end):
            with patch.object(monitor, "datetime") as wall:
                wall.now.return_value = at
                with self.assertRaises(SystemExit):
                    monitor.observe(log, tcp, None, None, night=Night)
            with self.assertRaises(SystemExit):
                shadow.watch(None, None, now=lambda: at, night=Night)

    def test_station_and_stand_across_midnight(self):
        at = datetime(2026, 12, 30)
        batch = frames(2840, [1], at - timedelta(seconds=5)) + frames(2840, [2], at)
        data = batch + batch.replace(b"codex:", "Стенд:".encode("cp1251"))
        with tempfile.TemporaryDirectory() as tmp, patch.object(monitor, "datetime") as wall, \
                patch.object(log, "datetime") as clock, patch.object(log, "shared_tail", return_value=data), \
                patch.object(log.time, "sleep") as wait, contextlib.redirect_stdout(io.StringIO()):
            parent = Path(tmp)
            folder = parent / Night.directory / Night.day
            old = parent / monitor.DIRECTORY
            old.mkdir()
            wall.now.return_value = clock.now.return_value = at
            wall.fromisoformat = datetime.fromisoformat
            clock.min, clock.strptime = datetime.min, datetime.strptime
            wait.side_effect = lambda _: (folder / "STOP").touch()
            monitor.observe(log, tcp, parent, parent, night=Night)
            for name, column in (("Station", 15), ("Bench", 1)):
                rows = monitor.counters(folder / (name + ".csv"), column, Night.start, at)
                self.assertEqual([v for _, v in rows], [1, 2])
            self.assertFalse(list(old.iterdir()))
            with self.assertRaises(FileExistsError):
                monitor.observe(log, tcp, parent, parent, night=Night)

    def test_pairs_stop_at_deadline(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tcp, "datetime") as wall, \
                patch.object(tcp, "snapshot", return_value=table(*pair(KUT, EP))), \
                patch.object(tcp.time, "sleep") as wait:
            home = Path(tmp)
            (home / Night.day).mkdir()
            wall.now.return_value = Night.end - timedelta(seconds=1)
            wait.side_effect = lambda _: setattr(wall.now, "return_value", Night.end)
            tcp.run(home, True, night=Night)
            rows = (home / Night.tcp / "Pairs.csv").read_text(encoding="utf-8-sig").splitlines()
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[1].count("PAIR"), 2)
            with self.assertRaises(SystemExit):
                tcp.run(home, True, night=Night)

    def test_fc03_excludes_prior_events_and_stops_by_elapsed_time(self):
        data = TX + ZERO + RX
        batch = data + data.replace(b"19:00:", b"22:00:")
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            ticks = 0

            def advance(dt):
                nonlocal ticks
                ticks += dt

            home = Path(tmp)
            shadow.watch(None, home, read=lambda _: batch, now=lambda: Night.end - timedelta(seconds=15),
                         clock=lambda: ticks, sleep=advance, night=Night)
            rows = (home / Night.shadow / "windows.jsonl").read_text().splitlines()
            self.assertEqual(ticks, 15)
            self.assertEqual(len(rows), 2)
            self.assertEqual(json.loads(rows[0])["distinct"], 1)
            self.assertFalse(json.loads(rows[1])["updates"])
            self.assertFalse((home / shadow.OUTPUT).exists())

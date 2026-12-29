"""Artificial MIB rows and a virtual clock. No network or platform API calls."""
import ctypes
from datetime import datetime
import pathlib
import struct
import tempfile
import unittest
from unittest.mock import patch

import oshsky_pair_tcp_watch as watch


KUT, BENCH = watch.PORTS
EP = 61302
OWNERS = (90411, 90412)


def row(src, dst, pid, state=5, addr=watch.LOCAL):
    return struct.pack("<I4s", state, watch.LOCAL) + (
        struct.pack(">Hxx4sHxx", src, addr, dst) + struct.pack("<I", pid))


def wire(*rows):
    return struct.pack("<I", len(rows)) + b"".join(rows)


def pair(port, client, owners=OWNERS):
    return row(client, port, owners[0]), row(port, client, owners[1])


def table(*kut):
    return watch.pairs(wire(*kut, *pair(BENCH, EP+1)))


class TcpWatch(unittest.TestCase):
    def setUp(self):
        self.initial = table(*pair(KUT, EP))
        self.record = watch.Watch(self.initial)

    def test_private_output_and_stable_pair(self):
        initial = self.record.sample(self.initial)
        self.assertEqual(initial, ["PAIR", "ESTABLISHED", "ESTABLISHED", 0, 1] * 2)
        self.assertEqual(self.record.sample(self.initial), initial)
        self.assertEqual(len(initial) + 2, len(watch.HEADER))
        self.assertEqual(watch.ENTRY.size, 24)

    def test_ignore_unrelated_and_listeners(self):
        unrelated = table(*pair(KUT, EP), row(EP+2, KUT, 11, addr=b"\x01"*4),
                          row(KUT, 0, 14, 2), row(4711, 4722, 15))
        self.assertEqual(unrelated, self.initial)

    def test_closing_and_time_wait(self):
        self.record.sample(self.initial)
        state = self.record.sample(table(row(KUT, EP, OWNERS[1], 8)))
        self.assertEqual(state[:5], ["TRANSITION", "-", "CLOSE_WAIT", 0, 0])
        closed = row(EP, KUT, 0, state=11)
        self.assertEqual(self.record.sample(table(closed))[:5], ["NONE", "-", "-", 1, 0])
        new = self.record.sample(table(*pair(KUT, EP+2), closed))
        self.assertEqual(new[3:5], [1, 2])
        self.assertEqual(new[9], 1)

    def test_switch_without_gap_and_different_owner(self):
        self.record.sample(self.initial)
        self.assertEqual(self.record.sample(table(*pair(KUT, EP+2)))[4], 2)
        other = table(*pair(KUT, EP, (90413, OWNERS[1])))
        self.assertEqual(self.record.sample(other)[0], "OWNER_CHANGED")
        with self.assertRaises(ValueError):
            watch.Watch(other)

    def test_extra_pairs_and_incomplete_baseline(self):
        many = table(*pair(KUT, EP), *pair(KUT, EP+2))
        self.assertEqual(self.record.sample(many)[0], "MULTIPLE")
        for broken in (many, table(), table(row(EP, KUT, OWNERS[0]))):
            with self.assertRaises(ValueError):
                watch.Watch(broken)

    def test_corrupt_snapshot_is_not_a_disconnect(self):
        for raw in (b"", wire(row(EP, KUT, 0))[:-1],
                    wire(row(EP, KUT, 1), row(EP, KUT, 1)), wire(row(EP, KUT, 1, 45))):
            with self.assertRaises(ValueError):
                watch.pairs(raw)

    def test_buffer_resize_and_flags(self):
        raw = wire(*pair(KUT, EP), *pair(BENCH, EP+1))
        def read(buf, size, sort, family, mode, reserved):
            self.assertEqual((sort, family, mode, reserved), (False, 2, 4, 0))
            if len(buf) == 65536:
                size._obj.value = 65560
                return 122
            self.assertEqual(len(buf), 65560)
            ctypes.memmove(buf, raw, len(raw))
            size._obj.value = len(raw)
            return 0
        with patch.object(watch, "tcp_reader", return_value=read):
            self.assertEqual(watch.snapshot(), self.initial)
        with patch.object(watch, "tcp_reader", return_value=lambda *args: 5):
            with self.assertRaises(OSError):
                watch.snapshot()

    def test_bounded_single_recording(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(watch, "datetime") as clock, \
                patch.object(watch, "snapshot", return_value=self.initial) as snapshot:
            base = pathlib.Path(folder)
            day = base / watch.DAY
            day.mkdir()
            clock.now.return_value = datetime(2026, 12, 29, 12)
            def stop(_):
                (day / "STOP").touch()
            with patch.object(watch.time, "sleep", side_effect=stop):
                watch.run(base, True)
            csv = base / watch.FOLDER / "Pairs.csv"
            output = csv.read_text(encoding="utf-8-sig")
            self.assertEqual(len(output.splitlines()), 2)
            for value in (*watch.PORTS, *OWNERS, EP, "127.0.0.1"):
                self.assertNotIn(str(value), output)
            with self.assertRaises(SystemExit):
                watch.run(base, True)
            (day / "STOP").unlink()
            with self.assertRaises(FileExistsError):
                watch.run(base, True)
            clock.now.return_value = watch.END
            snapshot.reset_mock()
            with self.assertRaises(SystemExit):
                watch.run(base, True)
            snapshot.assert_not_called()
            self.assertEqual(csv.read_text(encoding="utf-8-sig"), output)

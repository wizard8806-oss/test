"""Check the isolated responder, then optionally replay the actual PDW schedules.

python -B tools/test_oshsky_drive_sim.py [r1m.pdw r1q.pdw r1l.skm]
No connected equipment, serial driver or network is required.
"""
import csv
from contextlib import redirect_stderr
import io
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import oshsky_drive_sim as sim
from oshsky_modbus_readonly import crc16


def request(unit=1, address=0x1000, count=7, fn=3):
    data = struct.pack(">BBHH", unit, fn, address, count)
    return data + struct.pack("<H", crc16(data))


def read(unit, address, count):
    frame = sim.answer(request(unit, address, count))
    assert frame[:3] == bytes((unit, 3, count*2)) and crc16(frame) == 0
    return struct.unpack(f">{count}H", frame[3:-2])


class Port:
    def __init__(self, *frames, waiting=0):
        self.frames = iter(frames)
        self.in_waiting = waiting
        self.sent = []

    def read(self, size):
        assert size == 8
        return next(self.frames)

    def write(self, data):
        self.sent.append(data)
        return len(data)


class Bench(unittest.TestCase):
    def test_no_port_by_default(self):
        with patch.object(sim, "serial_module", side_effect=AssertionError):
            sim.main([])

    def test_port_requires_explicit_bench_and_complete_line_parameters(self):
        cfg = ["--baud", "9600", "--format", "8E1", "--log", "test.csv"]
        with patch.object(sim, "serial_module", side_effect=AssertionError), redirect_stderr(io.StringIO()):
            for args in (["--port", "COM1", *cfg], ["--isolated-bench", "--port", "COM1"],
                         ["--isolated-bench", "--port", "loop://", *cfg],
                         ["--isolated-bench", "--port", "COM1", "--seconds", "301", *cfg]):
                with self.assertRaises(SystemExit) as result:
                    sim.main(args)
                self.assertEqual(result.exception.code, 2)

    def test_preserve_log_and_close_port_on_malformed_data(self):
        with TemporaryDirectory() as tmp, patch.object(sim, "serial_module") as module:
            log = Path(tmp) / "session.csv"
            args = ["--isolated-bench", "--port", "COM1", "--baud", "9600",
                    "--format", "8E1", "--log", str(log)]
            device = module.return_value.Serial.return_value
            port = device.__enter__.return_value
            port.read.return_value = b"bad"
            with self.assertRaises(sim.UnexpectedFrame):
                sim.main(args)
            device.__exit__.assert_called_once()
            port.write.assert_not_called()
            before = log.read_bytes()
            with self.assertRaises(FileExistsError):
                sim.main(args)
            module.return_value.Serial.assert_called_once()
            self.assertEqual(log.read_bytes(), before)

    def test_table(self):
        self.assertEqual(len(sim.BLOCKS), 17)
        for key, words in sim.BLOCKS.items():
            self.assertEqual(read(*key), words)
        for unit in range(1, 5):
            self.assertEqual(read(unit, 0x1000, 7), (3, 0, 500, 0, 0, 0, 0))
            self.assertEqual(read(unit, 0x100e, 1), (350,))

    def test_no_reply_to_writes_broadcast_malformed_or_unlisted_requests(self):
        valid = request()
        for frame in [request(fn=i) for i in range(256) if i != 3] + [
                request(0), request(5), request(255), request(1, 0x1001),
                request(1, count=6), request(3, 0x1008, 1), request(2, 0xf001, 1),
                valid+valid, *(valid[:n] for n in range(1, 8)),
                *(bytes([valid[0] ^ (1 << j)])+valid[1:] for j in range(8))]:
            port = Port(frame)
            with self.assertRaises(sim.UnexpectedFrame):
                sim.listen(port, io.StringIO(), 2, 0)
            self.assertEqual(port.sent, [])

    def test_extra_traffic_stops_without_answer(self):
        port = Port(request(), waiting=1)
        with self.assertRaises(sim.UnexpectedFrame):
            sim.listen(port, io.StringIO(), 2, 0)
        self.assertEqual(port.sent, [])

    def test_timing_is_per_drive(self):
        port = Port(request(1), request(2), request(1))
        log = io.StringIO()
        with patch.object(sim.time, "monotonic",
                          side_effect=[0, 0, .01, .02, .8, 1, 1.1, 3, 3.51, 3.6, 4]):
            self.assertEqual(sim.listen(port, log, 4, 0), [2, 1, 0, 0])
        self.assertEqual([row["snapshot_interval_ms"] for row in csv.DictReader(
            io.StringIO(log.getvalue()))], ["", "", "3500"])
        self.assertEqual([data[0] for data in port.sent], [1, 2, 1])

    def test_no_late_reply(self):
        port = Port(request())
        with patch.object(sim.time, "monotonic", side_effect=[0, 0, .99, 1]):
            self.assertEqual(sim.listen(port, io.StringIO(), 1, 0), [0]*4)
        self.assertEqual(port.sent, [])


def replay(raw):
    from test_oshsky_r1q import PollCPU
    from validate_oshsky_r1q_panel import REGISTERS

    cpu = PollCPU(raw)
    # The last column in the FUN150 table uses one-based addresses.
    assert all(row[1] == 1 and row[5] == 4 for row in cpu.rows)
    keys = {(r[0], r[6]-1, r[2]) for r in cpu.rows}
    assert len(cpu.rows) == 18 and keys == set(sim.BLOCKS)
    rows, seen, lengths = [], set(), set()
    slot = 0
    while len(rows) < 650:
        active = cpu.active()
        lengths.add(len(active))
        row = active[slot]
        key = (row[0], row[6]-1, row[2])
        seen.add(key)
        words = read(*key)
        delay = (4, 4, 3)[slot % 3]
        for age in range(delay):
            if age == delay-1:
                cpu.tick(len(rows), slot, received=words)
            else:
                cpu.tick(len(rows))
            rows.append([cpu.get(reg) for reg in REGISTERS])
        slot = (slot + 1) % len(cpu.active())
    assert not cpu.transmissions and seen == keys
    assert all(row[:8] == [0]*8 and set(row[10:14]) <= {0, 1} for row in rows)
    assert all(cpu.regs["D", n] == 350 for n in [212, 216, 217, 218])
    assert all(n > 0 for n in rows[-1][-4:])
    return rows[:650], lengths


def compare(base, candidate, skm):
    from audit_oshsky_r1m import PDW, SKM, checked
    from prepare_oshsky_r1q import CANDIDATE
    from validate_oshsky_r1q_panel import DRIVER, HEADER, macro_mirrors, panel

    first, second = macro_mirrors(checked(skm, SKM))
    assert first == second
    with TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path / "MacroInit.h").write_text(HEADER, encoding="utf-8")
        macro = first[4:].decode("utf-16-be").replace("\r", "")
        (path / "panel.c").write_text(macro + DRIVER, encoding="utf-8")
        subprocess.run(["gcc", "-std=c11", "-O1", "panel.c", "-o", "panel"], cwd=path, check=True)
        for name, file, digest in (("r1m", base, PDW), ("r1q", candidate, CANDIDATE)):
            rows, lengths = replay(checked(file, digest))
            gaps, missing, _ = panel(path / "panel", rows)
            print(name, "lengths", sorted(lengths), "drive 3 gaps (ticks)", gaps,
                  "hidden per channel (ticks)", missing)
            if name == "r1q":
                assert lengths == {10} and missing == [0]*4
            else:
                assert lengths == {10, 18} and gaps == [16]*6 and all(missing)


if __name__ == "__main__":
    if len(sys.argv) == 4:
        compare(*map(Path, sys.argv[1:]))
    else:
        unittest.main()

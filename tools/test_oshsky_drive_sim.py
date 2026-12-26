"""Check the isolated responder, then optionally replay the actual PDW schedules.

python -B tools/test_oshsky_drive_sim.py [r1m.pdw r1q.pdw r1l.skm]
python -B tools/test_oshsky_drive_sim.py --field r1q.pdw Manual_Reasons.skm
No connected equipment, serial driver or network is required.
"""
import csv
from contextlib import redirect_stderr
import io
from itertools import groupby
import json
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
        self.waiting = waiting
        self.buffer = b""
        self.sent = []

    @property
    def in_waiting(self):
        return self.waiting + len(self.buffer)

    def read(self, size):
        if size == 1:
            assert not self.buffer
            self.buffer = next(self.frames)
        else:
            assert size == 7
        data, self.buffer = self.buffer[:size], self.buffer[size:]
        return data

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
            port.read.side_effect = [b"b", b"ad"]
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
        with self.assertRaisesRegex(sim.UnexpectedFrame, "length 0/8"):
            sim.answer(b"")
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
                          side_effect=[0, 0, .003, .01, .02, .8, .993, 1, 1.1, 3, 3.503, 3.51, 3.6, 4]):
            self.assertEqual(sim.listen(port, log, 4, 0), [2, 1, 0, 0])
        self.assertEqual([row["snapshot_interval_ms"] for row in csv.DictReader(
            io.StringIO(log.getvalue()))], ["", "", "3500"])
        self.assertEqual([data[0] for data in port.sent], [1, 2, 1])

    def test_no_late_reply(self):
        port = Port(request())
        with patch.object(sim.time, "monotonic", side_effect=[0, 0, .983, .99, 1]):
            self.assertEqual(sim.listen(port, io.StringIO(), 1, 0), [0]*4)
        self.assertEqual(port.sent, [])

    def test_frame_crossing_an_idle_read_deadline(self):
        # At 9600 8N1 the last seven bytes take about 7.3 ms. An 8-byte
        # read started while idle could expire at any of the seven splits.
        for timeout in (.030, .200):
            for split in range(1, 8):
                with self.subTest(timeout=timeout, split=split):
                    self.check_split(timeout, split)

    def check_split(self, timeout, split):
        frame = request(3)
        first = timeout - (split - 0.5)*10/9600
        due = [first + i*10/9600 for i in range(8)]
        clock = [0.000]
        data = bytearray(frame)
        port = Port()

        def timed_read(size):
            end = clock[0] + timeout
            result = bytearray()
            while due and due[0] <= end and len(result) < size:
                clock[0] = due.pop(0)
                result.append(data.pop(0))
            if len(result) < size:
                clock[0] = end
            return bytes(result)

        port.read = timed_read
        self.assertEqual(sum(t <= timeout for t in due), split)
        with patch.object(sim.time, "monotonic", side_effect=lambda: clock[0]):
            self.assertEqual(sim.listen(port, io.StringIO(), 0.35, 0), [0, 0, 1, 0])
        self.assertEqual(port.sent, [sim.answer(frame)])

    def test_short_corrupt_and_late_frames_stop_with_distinct_reasons(self):
        frame = request()
        for data, elapsed, reason in [
                (frame[:4], .030, "request length 4/8"),
                (frame[:-1]+bytes([frame[-1] ^ 1]), .008, "request CRC mismatch"),
                (frame, .045, "request assembly timeout")]:
            port = Port(data, frame)
            log = io.StringIO()
            with patch.object(sim.time, "monotonic", side_effect=[0, 0, 0, elapsed]):
                with self.assertRaisesRegex(sim.UnexpectedFrame, reason):
                    sim.listen(port, log, 1, 0)
            self.assertEqual(port.sent, [])
            self.assertEqual(next(port.frames), frame)
            self.assertEqual(list(csv.DictReader(io.StringIO(log.getvalue())))[0]["status"], reason)


def replay(raw, *, ticks=(4, 4, 3), fault=None, moving=0, busy_ticks=None):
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
        delays = busy_ticks if busy_ticks and 150 <= len(rows) < 500 else ticks
        delay = delays[slot % len(delays)]
        for age in range(delay):
            t = len(rows)
            event = fault if 300 <= t < 420 else None
            if age != delay - 1 or event == "silence":
                cpu.tick(t)
            elif event == "all-errors" or (event == "drive-3" and key == (3, 0x1000, 7)):
                cpu.tick(t, slot, failed=True)
            else:
                # Change only the in-memory input to the PLC model. The
                # physical bench responder must always report standstill.
                sample = words
                if 150 <= t < 500 and key[1:] == (0x1000, 7) and moving & (1 << (key[0]-1)):
                    sample = (1, 0, 500, 350, 0, 0, 143)
                cpu.tick(t, slot, received=sample)
            rows.append([cpu.get(reg) for reg in REGISTERS])
            if event == "heartbeat":
                rows[-1][8] = rows[299][8]  # Freeze only R2508 as seen by the HMI.
        slot = (slot + 1) % len(cpu.active())
    assert not cpu.transmissions and seen == keys
    assert all(set(row[10:14]) <= {0, 1, 2} for row in rows)
    for i in range(4):
        measured = {(row[i], row[4+i], row[10+i]) for row in rows if row[10+i]}
        expected = {(0, 0, 1)}
        if moving & (1 << i):
            expected.add((350, 143, 2))
        assert measured == expected
    if not moving:
        assert all(row[:8] == [0]*8 for row in rows)
    assert all(cpu.regs["D", n] == 350 for n in [212, 216, 217, 218])
    assert all(n > 0 for n in rows[-1][-4:])
    return rows[:650], lengths


def cycle_delays(period):
    """Ten r1q slot delays in 100 ms ticks. Use a mixed 2.7 s example."""
    if period == 27:
        return (3, 3, 2, 3, 2, 3, 3, 3, 2, 3)
    return tuple(period // 10 + (j < period % 10) for j in range(10))


def check_display_expiry(program, raw):
    from validate_oshsky_r1q_panel import panel

    for period in (27, 37, 49, 50, 51, 60):
        expected = {51: [1]*12, 60: [10]*10}.get(period, [])
        for moving in (0, 2):
            rows, lengths = replay(raw, ticks=cycle_delays(period), moving=moving)
            assert lengths == {10}
            gaps, hidden, _ = panel(program, rows)
            assert gaps == expected and hidden == [sum(expected)]*4, (period, moving, gaps, hidden)
    print("PASS r1q six periods at rest and with drive 2 moving, including 49, 50 and 51 ticks")


def check_standstill_display(program, raw):
    """Valid zeros, then a 12 s interruption and recovery. No physical I/O."""
    from validate_oshsky_r1q_panel import displayed

    # Hypothetical 2.7 s sweep. Keep scheduling slots during a loss to
    # distinguish a failed completion from the absence of any completion.
    ticks = cycle_delays(27)
    for fault, expected in ((None, 15), ("drive-3", 0b1011), ("heartbeat", 0),
                            ("all-errors", 0), ("silence", 0)):
        rows, lengths = replay(raw, ticks=ticks, fault=fault)
        assert lengths == {10}
        for step, lag in ((1, 0), (5, 2), (10, 5)):
            for phase in range(step):
                events = displayed(program, rows, step, lag, phase=phase)
                for t, mask, *_ in events:
                    if t < 300 or t >= 500 or fault is None:
                        assert mask == 15, (fault, step, phase, t, mask)
                    elif 360 <= t < 420:
                        assert mask == expected, (fault, step, phase, t, mask)
                    elif fault in ("drive-3", "heartbeat"):
                        assert mask in (15, expected), (fault, step, phase, t, mask)
    print("PASS r1q standstill, individual loss, heartbeat, failures, silence and recovery")


def check_poll_enable(raw):
    """Evaluate the saved EN predicate alone, without executing FUN150."""
    from audit_oshsky_r1m import indexed
    from build_cascade_r10 import bit, w
    from prepare_oshsky_r1q import POLL
    from validate_oshsky_stop4_capture import TableCPU
    from validate_three_pump_pdw_candidate import Machine as Logic

    nets = indexed(raw)[1]
    idle = [body for label, body in nets.items()
            if label.startswith(("65.S68 |", "65.K75 |", "65.F34 |"))]
    assert len(idle) == 3
    # Observe EN at the first TR0 reload, before the other two FUN150 inputs.
    boundary = w(0x6400, 0x9fea, 0x6400, 0x9fea, 0xf31b, 0x2684, 0x4258)
    assert nets[POLL].count(boundary) == 1
    predicate = nets[POLL].split(boundary)[0] + bit("OUT", 600)
    # Only vary one busy signal at a time. No worker is started here.
    for busy in (None, 670, 680, 690, 1027, 908, 808):
        for mask in range(16):
            cpu = TableCPU()
            cpu.bits["M", 1936] = cpu.bits["M", 1921] = True
            cpu.bits["M", 740] = cpu.bits["M", 1000] = bool(mask)
            for i in range(4):
                cpu.bits["Y", i+1] = bool(mask & (1 << i))
            if busy is not None:
                cpu.bits["M", busy] = True
            for code in idle + [predicate]:
                Logic.execute(cpu, code)
            assert cpu.bits["M", 600] == (busy is None), (busy, mask)
            assert not cpu.transmissions
    print("PASS poll EN: 16 RUN masks, idle and six competing states")


def check_movement(program, raw, name):
    """Separate the value in an FC03 reply from the interval between replies."""
    from validate_oshsky_r1q_panel import displayed

    def masks(rows):
        return [e[1] for e in displayed(program, rows)]

    reference, lengths = replay(raw)
    baseline = masks(reference)
    for moving in (1, 2, 4, 8, 15):
        rows, sizes = replay(raw, moving=moving)
        assert sizes == lengths and masks(rows) == baseline
        # Compare validity, sample counters and the common clock at every tick.
        assert all((a[8], a[-4:], list(map(bool, a[10:14]))) ==
                   (b[8], b[-4:], list(map(bool, b[10:14])))
                   for a, b in zip(reference, rows, strict=True))
        for i in range(4):
            status = 2 if moving & (1 << i) else 1
            assert any(row[10+i] == status for row in rows[250:450])
            assert all(row[10+i] != 2 for row in rows[570:])
    print(name, "0 -> 35 -> 0 Hz, each drive and all four: visibility unchanged at equal timing")

    # Only slow the delivery of replies during the simulated working interval.
    # The same delay with the drive stopped is the negative control.
    for delayed in ((4, 4, 3), (5, 5, 5), (6, 5, 5)):
        params = dict(ticks=(2, 3, 3), busy_ticks=delayed)
        stopped, _ = replay(raw, **params)
        active, _ = replay(raw, moving=2, **params)
        visible = masks(active)
        assert visible == masks(stopped)
        hidden = [sum(not (mask & (1 << i)) for mask in visible[200:440])
                  for i in range(4)]  # t=25.0..48.9 s, after the first 5 s of warmup
        assert all(mask == 15 for mask in visible[:90] + visible[-50:])
        print(name, "delays", delayed, "hidden per drive / 240 ticks", hidden)
        if delayed == (4, 4, 3):
            gaps = [sum(1 for _ in group) for lost, group in
                    groupby(visible, lambda mask: not (mask & 2)) if lost]
            assert gaps == ([7, 16, 16, 16] if name == "r1m" else [])
        if name == "r1q" and delayed != (6, 5, 5):
            assert hidden == [0] * 4
        else:
            assert all(hidden)

    if name == "r1q":
        for fault, expected in (("drive-3", 0b1011), ("heartbeat", 0)):
            rows, _ = replay(raw, moving=2, ticks=cycle_delays(27), fault=fault)
            for t, mask, *_ in displayed(program, rows):
                if 360 <= t < 420:
                    assert rows[t][1] == 350 and rows[t][11] == 2
                    assert mask == expected
                if 460 <= t < 500:
                    assert mask == 15
        print("PASS drive 2 at 35 Hz: missing drive 3, frozen R2508 and recovery")


def field_pair(pdw, skm):
    """Check both private files before compiling the macro or replaying any rows."""
    from audit_oshsky_r1m import checked
    from prepare_oshsky_r1q import CANDIDATE

    record = Path(__file__).resolve().parents[1] / "docs/objects/oshsky-4p-scada.json"
    pair = json.loads(record.read_text(encoding="utf-8"))["engineeringBaseline"]
    if pair["plc"]["sha256"] != CANDIDATE:
        raise ValueError("The selected PLC requires a new schedule test")
    plc = checked(pdw, pair["plc"]["sha256"])
    hmi = checked(skm, pair["hmi"]["sha256"])
    if (len(plc), len(hmi)) != (pair["plc"]["bytes"], pair["hmi"]["bytes"]):
        raise ValueError("Unexpected size for the selected pair")
    print("Matched by size and SHA-256:", pair["plc"]["name"], pair["hmi"]["name"])
    return plc, hmi


def replay_projects(projects, hmi, header):
    from validate_oshsky_r1q_panel import DRIVER, macro_mirrors, panel

    first, second = macro_mirrors(hmi)
    assert first == second
    with TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path / "MacroInit.h").write_text(header, encoding="utf-8")
        macro = first[4:].decode("utf-16-be").replace("\r", "")
        (path / "panel.c").write_text(macro + DRIVER, encoding="utf-8")
        subprocess.run(["gcc", "-std=c11", "-O1", "panel.c", "-o", "panel"], cwd=path, check=True)
        for name, raw in projects:
            check_poll_enable(raw)
            check_movement(path / "panel", raw, name)
            rows, lengths = replay(raw)
            gaps, missing, _ = panel(path / "panel", rows)
            print(name, "lengths", sorted(lengths), "drive 3 gaps (ticks)", gaps,
                  "hidden per channel (ticks)", missing)
            if name == "r1q":
                assert lengths == {10} and missing == [0]*4
                check_standstill_display(path / "panel", raw)
                check_display_expiry(path / "panel", raw)
            else:
                assert lengths == {10, 18} and gaps == [16]*6 and all(missing)


def compare(base, candidate, skm):
    from audit_oshsky_r1m import PDW, SKM, checked
    from prepare_oshsky_r1q import CANDIDATE
    from validate_oshsky_r1q_panel import HEADER

    replay_projects([("r1m", checked(base, PDW)), ("r1q", checked(candidate, CANDIDATE))],
                    checked(skm, SKM), HEADER)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--field"]:
        if len(sys.argv) != 4 or not __debug__:
            raise SystemExit("Use Python without -O and supply --field PLC.pdw HMI.skm")
        from validate_oshsky_manual_reasons import MANUAL_HEADER

        plc, hmi = field_pair(Path(sys.argv[2]), Path(sys.argv[3]))
        replay_projects([("r1q", plc)], hmi, MANUAL_HEADER)
    elif len(sys.argv) == 4:
        compare(*map(Path, sys.argv[1:]))
    else:
        unittest.main()

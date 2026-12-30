"""Execute only the added Stand networks on a private PDW and synthetic inputs.

RTC words are already binary in this experiment. No physical clock, COM, TCP,
drive command or full PLC runtime. The original project is never overwritten.
"""
import argparse
from datetime import datetime, timedelta
from pathlib import Path
from struct import unpack

from audit_oshsky_r1m import indexed, short
from build_cascade_r10 import r
from oshsky_gateway_lab.stand_block import SIZE, admit, decode, wire
from oshsky_gateway_lab.stand_rtc import Format
from oshsky_gateway_lab.station_rtc import Trust, millis
from oshsky_gateway_lab.zero_stream import Rejected
from prepare_oshsky_stand_block import BANK, COUNT, STAGE, plan, prepare
from test_oshsky_r1q import scans
from validate_oshsky_stop4_capture import TableCPU

START = datetime(2026, 12, 31, 23, 59, 50)


class StandCPU(TableCPU):
    """Execute MOV and BT_M on the existing model, add edge-sensitive FUN15."""
    def __init__(self):
        super().__init__()
        self.allowed = set(range(STAGE, STAGE+COUNT)) | set(range(BANK, BANK+COUNT))
        self.seen = set()

    def reg(self, operand):
        if 0x340 <= operand <= 0x34c and operand % 2 == 0:
            return "R", 4128 + (operand-0x340)//2
        return super().reg(operand)

    def get(self, operand):
        if operand == 0x9f6:
            return sum(int(self.bits.get(("M", 1952+i), False)) << i for i in range(16))
        return super().get(operand)

    def put(self, operand, value):
        bank, index = self.reg(operand)
        if bank != "R" or index not in self.allowed:
            raise AssertionError("Unexpected write outside lab banks")
        self.seen.add(index)
        super().put(operand, value)

    def execute(self, code):
        op, addr = unpack(">HH", code[-4:])
        if op not in (0xf096, 0xf097):
            return super().execute(code)
        # Use the same interpreter for the prefix. A private temporary bit
        # captures the result of the gate without changing the program.
        key = ("M", 0)
        assert key not in self.bits
        super().execute(code[:-4] + bytes.fromhex("c810"))
        level = self.bits.pop(key)
        if level and not self.edges.get(addr, False):
            low = self.get(addr)
            self.put(addr, low+1)
            if op == 0xf097 and low == 65535:
                self.put(addr+2, self.get(addr+2)+1)
        self.edges[addr] = level

    def bank(self):
        return tuple(self.get(r(BANK+i)) for i in range(COUNT))

    def run(self, program, stamp):
        for i, value in enumerate((stamp.second, stamp.minute, stamp.hour, stamp.day,
                                   stamp.month, stamp.year-2000, (stamp.weekday()+1) % 7)):
            self.regs["R", 4128+i] = value
        for body in program:
            self.execute(body)
        assert not self.transmissions
        return self.bank()


def replay(raw, program):
    """Include the saved row selector and completion logic from the r1q replay."""
    cpu, frames = StandCPU(), []
    cpu.bits["M", 1954] = True
    cpu.regs.update({("R", 2329): 27110, ("R", 2554): 32, ("R", 2306): 4,
                     ("R", 2302): 278, ("R", 2303): 1, ("R", 2308): 1})
    # Guard words before/after each range. R3080 is populated by the selector.
    for n in (STAGE-1, STAGE+COUNT, BANK-1):
        cpu.regs["R", n] = 0x5aa5
    expected = [0, 0]
    for tick, poll, _ in scans(raw, passes=18, reject=lambda t, slot: 150 <= t < 230 and slot == 4):
        cpu.regs.update(poll.regs)
        cpu.bits.update(poll.bits)
        cpu.bits["M", 1924] = tick == 0
        cpu.bits["M", 1922] = tick % 10 < 5
        if poll.bits["M", 602] and not poll.bits["M", 601]:
            slot = poll.regs["D", 300]
            if slot in (4, 5):
                expected[slot-4] += 1
        sec = tick//10
        row = cpu.run(program, START + timedelta(seconds=sec))
        assert poll.get(r(3080)) == cpu.get(r(3080))
        assert all(cpu.get(r(n)) == 0x5aa5 for n in (STAGE-1, STAGE+COUNT, BANK-1))
        if tick % 10:
            assert row == frames[-1]
        else:
            assert row[:5] == (sec+1, 0, 1, *expected)
            assert row[:3] == row[-3:] and row[13] == sec
            frames.append(row)
        assert not poll.transmissions
    assert cpu.allowed - cpu.seen == {STAGE+1} and len(frames) == 67  # no carry yet
    print(f"{tick+1} scans, {len(frames)} images, analogue events {expected}, guards OK")
    return frames


def verify_frames(frames, observed=None):
    """Use the fixture clock as the independent reference, never the reply."""
    data = b"".join(map(wire, frames))
    if observed is not None:
        captured = observed.read_bytes()
        if captured != data:
            raise ValueError("Isolated transport changed fixture")
        data = captured
    reference = Trust(1, 180, millis(START, 180), 0, 250, 0, 180000)
    convention = Format("binary", 7)
    previous = decode(data[:SIZE], convention=convention)
    assert previous.stamp == START
    late = 0
    for t in range(1, len(frames)):
        current = decode(data[t*SIZE:(t+1)*SIZE], convention=convention)
        assert current.stamp == START + timedelta(seconds=t)
        assert current.revision == t+1 and current.words == frames[t]
        normal = admit(current, previous, trust=reference, now=t*1000+500)
        assert normal.age_ms == (0, 750) and normal.run_mask == 4
        for delay in (12916, 13151, 60000):
            try:
                admit(current, previous, trust=reference, now=t*1000+delay)
            except Rejected as exc:
                assert "possibly late" in str(exc)
                late += 1
            else:
                raise AssertionError("Stale publication passed")
        previous = current
    print(f"After reference: {len(frames)-1} passed, {late} delayed copies rejected")
    return data


def long_run(codes, program):
    """25 virtual hours. Two levels per second, no speed or accuracy claim."""
    pulse = codes["95.A100 | PLC_ALIVE_COUNTER#1"]
    assert pulse == bytes.fromhex("4f92f09620305feb")
    cpu = StandCPU()
    cpu.allowed.add(2840)  # only the existing heartbeat network may write here
    cpu.bits["M", 1954] = True
    cpu.regs["R", 2329], cpu.regs["R", 2554] = 27110, 32
    cpu.regs["R", 2302], cpu.regs["R", 2303] = 278, 1
    clock = Trust(1, 180, millis(START, 180), 0, 250, 0, 91000000)
    convention = Format("binary", 7)
    midnight = wraps = accepted = 0
    previous = None
    for t in range(90001):
        stamp = START + timedelta(seconds=t)
        for high in (True, False):
            cpu.bits["M", 1924] = high and t == 0
            cpu.bits["M", 1922] = high
            cpu.execute(pulse[:-2])  # omit the trailing open circuit
            cpu.allowed.remove(2840)
            row = cpu.run(program, stamp)
            cpu.allowed.add(2840)
            if high:
                current = decode(wire(row), convention=convention)
                assert current.revision == t+1 and current.stamp == stamp
                assert current.pressure_counts == (0, 0)  # no sensor event
                if previous is not None:
                    admit(current, previous, trust=clock, now=1000*t+500)
                    accepted += 1
                    midnight += previous.stamp.date() != current.stamp.date()
                    wraps += previous.words[13] > current.words[13]
                previous = current
            else:
                assert row == previous.words
    assert (midnight, wraps, accepted) == (2, 1, 90000)
    print(f"25h, {accepted} after reference, {midnight} date changes, {wraps} heartbeat wrap")


def main(pdw, skm, target, *, soak=False):
    if not __debug__:
        raise RuntimeError("Assertions required")
    raw = target.read_bytes()
    if prepare(pdw, skm) != raw:
        raise ValueError("Unexpected copy")
    _, codes = indexed(raw)
    program = [codes[short(label)] for label, _ in plan()]
    frames = replay(raw, program)
    if soak:
        long_run(codes, program)
    if target.read_bytes() != raw:
        raise ValueError("Copy changed during replay")
    return frames


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("pdw", "skm", "target"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--soak", action="store_true", help="Replay 25 virtual hours")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fixtures", type=Path, help="Write synthetic frames to a new file")
    mode.add_argument("--observed", type=Path, help="Check a StandBlockReplay output file")
    args = parser.parse_args()
    data = verify_frames(main(args.pdw, args.skm, args.target, soak=args.soak), args.observed)
    if args.fixtures is not None:
        with args.fixtures.open("xb") as stream:
            stream.write(data)

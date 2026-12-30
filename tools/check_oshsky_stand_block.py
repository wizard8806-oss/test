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


def main(pdw, skm, target):
    if not __debug__:
        raise RuntimeError("Assertions required")
    raw = target.read_bytes()
    if prepare(pdw, skm) != raw:
        raise ValueError("Unexpected copy")
    _, codes = indexed(raw)
    program = [codes[short(label)] for label, _ in plan()]
    frames = replay(raw, program)
    if target.read_bytes() != raw:
        raise ValueError("Copy changed during replay")
    return frames


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("pdw", "skm", "target"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    main(args.pdw, args.skm, args.target)

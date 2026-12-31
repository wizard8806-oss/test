"""Read-only replay of quality gates in a SHA-pinned Stand r1q file.

Inject main and analogue completions in memory. No FUN150, serial interface,
network, PLC download, sensor calibration or physical outputs. Only quality,
source and link bits are evaluated. The timer step in PollCPU is 100 ms.
"""
import argparse
from pathlib import Path

from audit_oshsky_r1m import checked, indexed, short
from build_cascade_r10 import bit, r, w
from prepare_oshsky_r1q import CANDIDATE
from test_oshsky_r1q import PollCPU
from validate_three_pump_pdw_candidate import Machine as Logic


def gates(raw):
    _, nets = indexed(raw)
    # Use the original order. 10.02 reads the previous scan's M620 and
    # the sensor break tests follow the pressure source selector.
    labels = ["10.02", *(f"65.{i}" for i in (*range(13, 19), *range(31, 35))),
              "95.088", "95.089", "95.103", *(f"95.A{i:03}" for i in range(14, 18))]
    chosen = [(short(k), code) for k, code in nets.items() if short(k) in labels]
    assert [name for name, _ in chosen] == labels
    # M1559..1562 contribute bits 9..12 to the low alarm word.
    for i in range(4):
        key = f"95.W{14+i:03} | WORD_ALARM_BIT_{9+i:02}#1"
        value = 1 << (9+i)
        assert nets[key] == (bit("ORG", 1559+i)
                             + w(0x7fe8, 0xf664, r(2550), 65536-value, r(2550)))
    return [body for _, body in chosen]


def observe(cpu, program):
    # Allow the selection and its published quality to settle without any
    # further exchanges or timer ticks. This is not a full PLC scan.
    for _ in range(3):
        for body in program:
            Logic.execute(cpu, body)
    assert not cpu.transmissions
    lost = sum(int(cpu.bits["M", 1559+i]) << i for i in range(4))
    states = tuple(cpu.get(r(2510+i)) for i in range(4))
    fresh = tuple(cpu.get(r(3616+i)) for i in range(4))
    return cpu.get(r(2303)), cpu.get(r(2308)), states, fresh, lost


def cycle(cpu, first, responding, analogue=200, frequency=0):
    for row in range(8):
        ok = bool(responding & (1 << (row % 4)))
        data = (3, 0, 0, frequency, 0, 0, 0) if row < 4 else (analogue,)
        cpu.tick(first + 2*row, row, failed=not ok, received=data if ok else None)
        cpu.tick(first + 2*row + 1)


def exercise(path):
    raw = checked(path, CANDIDATE)
    program = gates(raw)
    for mask in range(16):
        cpu = PollCPU(raw)
        cycle(cpu, 1, mask)
        stopped = tuple((mask >> i) & 1 for i in range(4))
        source = (mask & -mask).bit_length()
        assert observe(cpu, program) == (int(bool(mask)), source, stopped, stopped, 15 ^ mask)

    all_four, none = (1,) * 4, (0,) * 4
    for ai, valid in ((149, 0), (150, 1), (200, 1)):
        cpu = PollCPU(raw)
        cycle(cpu, 1, 15, analogue=ai)
        assert observe(cpu, program) == (valid, valid, all_four, all_four, 0)
    for hz_word, state in ((0, 1), (1, 2), (5990, 2), (5991, 0), (65535, 0)):
        cpu = PollCPU(raw)
        cycle(cpu, 1, 15, frequency=hz_word)
        assert observe(cpu, program) == (1, 1, (state,) * 4, all_four, 0)

    # One drive responded. Its pressure response can keep the general link
    # alive while the seven-word snapshot has gone stale.
    for keep_ai in (False, True):
        cpu = PollCPU(raw)
        cpu.regs["R", 2893] = 1  # constant used by the saved sequence increment
        cpu.tick(1, 4, received=(200,))
        cpu.tick(10, 0, received=(3, 0, 0, 0, 0, 0, 0))
        seq = cpu.get(r(3624))
        for t in range(11, 60):
            if keep_ai and t == 40:
                cpu.tick(t, 4, received=(200,))
            else:
                cpu.tick(t)
        first = (1, 0, 0, 0)
        assert observe(cpu, program) == (1, 1, first, first, 14)
        cpu.tick(60)
        valid = int(keep_ai)
        assert observe(cpu, program) == (valid, valid, none, none, 15-valid)
        assert seq == cpu.get(r(3624)) and cpu.get(r(2840)) == 6
        cpu.tick(61, 0, received=(3, 0, 0, 0, 0, 0, 0))
        assert observe(cpu, program) == (1, 1, first, first, 14)
        assert cpu.get(r(3624)) == seq + 1
    assert checked(path, CANDIDATE) == raw
    print("OK: 16 responder masks, 3 analogue levels, 5 frequency words, 2 timeout/recovery cases")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    if not __debug__:
        parser.error("Assertions must be enabled")
    exercise(parser.parse_args().project)

"""Offline replay of selected networks from the pinned FULL guard project.

Synthetic DONE/error/row data feed the archive logic. Only the software model's
write order is checked here. No bus worker, real PLC or port service executes.
"""
from argparse import ArgumentParser
from dataclasses import replace
from datetime import timedelta
from itertools import product
from pathlib import Path
from struct import unpack

from audit_oshsky_r1m import checked, indexed, short
from build_cascade_r10 import bit, r, w
from check_oshsky_stand_joint import BINARY, CLOCK, START, JointCPU, JointPoll
from oshsky_gateway_lab.stand_guard import receive, synthetic
from oshsky_gateway_lab.zero_stream import Rejected
from prepare_oshsky_stand_guard import BANK, BEGIN, COUNT, EDGE, END, STAGE, guard_plan
from prepare_oshsky_stand_joint import SIM_HZ, TEST_VALUES

FULL = "b564ac9c2646aca055bd5c57293d2e424128f92b6e387d75251396e897110460"
ORDER = (3079, *range(3000, 3078), 3078)


class GuardCPU(JointCPU):
    def __init__(self):
        super().__init__()
        self.guards = (STAGE-1, STAGE+COUNT, BANK-1)
        self.allowed.update((BEGIN, END))
        self.previous_done = False
        self.trace = []

    def put(self, operand, value):
        family, n = self.reg(operand)
        if family == "R" and n >= BANK:
            self.trace.append((n, value & 65535))
        super().put(operand, value)

    def execute(self, code):
        # Evaluate TU before any qualifiers. Even a failed or boot completion
        # consumes the edge. The remainder is interpreted from the saved bytes.
        if code.startswith(w(0xe000)):
            assert code == (w(0xe000) + bit("ORG", 602) + w(0xcffb)
                            + bit("ANDN", 1924) + bit("OUT", EDGE))
            done = self.bits["M", 602]
            self.bits["M", 602] = done and not self.previous_done
            super().execute(code[2:4] + code[6:])
            self.previous_done = self.bits["M", 602] = done
            return
        op, dest = unpack(">HH", code[-4:])
        if op == 0xf496:  # plain INC, including the analogue and rebase counters
            assert dest in {r(STAGE+j) for j in (2, 11, 14, 17, 20)}
            assert ("M", 0) not in self.bits
            super().execute(code[:-4] + bit("OUT", 0))
            if self.bits.pop(("M", 0)):
                self.put(dest, self.get(dest)+1)
            return
        super().execute(code)


def edge_cases(codes, program):
    cpu = GuardCPU()
    total = 0
    for i in range(4):
        response, = (v for k, v in codes.items() if short(k) == f"65.{19+3*i}")
        for done, prev, error, boot, row, tag in product(
                (0, 1), (0, 1), (0, 1), (0, 1), range(10), (259, 515, 771, 1027, 256*(1+i)+6)):
            cpu.set(M602=done, M601=error, M1924=boot, D300=row, D301=tag)
            cpu.previous_done = prev
            cpu.execute(response)
            cpu.execute(program[2])
            edge = done and not (prev or boot)
            assert cpu.bits["M", EDGE] == edge and cpu.previous_done == done
            dest = STAGE+11+3*i
            cpu.put(r(dest), 65535)
            cpu.execute(program[4+i])
            valid = edge and not error and row == i+4 and tag == 256*(1+i)+3
            assert cpu.get(r(dest)) == (0 if valid else 65535)
            total += 1
    for mask, edge in product(range(16), (0, 1)):
        for i in range(4):
            cpu.bits["M", 1744+i] = bool(mask & (1 << i))
        cpu.bits["M", EDGE] = edge
        cpu.put(r(STAGE+2), 65535)
        cpu.execute(program[3])
        assert cpu.get(r(STAGE+2)) == (0 if mask and not edge else 65535)
    print("AI2 gate cases", total, "main pulse masks and edge cases", 32)


def interrupted(previous, writes):
    # Stop after each of BEGIN and the following 78 stores. These are
    # model snapshots, not a claim about the actual port's execution order.
    bank = list(previous) + [previous[0], previous[0]]
    for address, value in writes[:-1]:
        bank[address-BANK] = value
        end, begin = bank[-2:]
        stalled = synthetic(end, bank[:COUNT], end, begin, start=0, finish=500)
        try:
            stalled.checked(BINARY)
        except Rejected as error:
            assert str(error) == "publication overlapped read"
        else:
            raise AssertionError("accepted an unfinished publication")


def capture(row, start):
    # Equality with both scalar markers checked at every completed publication.
    return synthetic(row[0], row, row[0], row[0], start=start, finish=start+500)


def read(row, ref, sec):
    # Simulated re-calibration on the reference. Never trust the new row's
    # period to override a discrepancy.
    return receive(capture(row, sec*1000), capture(ref, 0), convention=BINARY,
                   trust=replace(CLOCK, boot=ref[2]), now=sec*1000+500)


def reject(row, ref, sec, reason):
    try:
        read(row, ref, sec)
    except Rejected as error:
        assert str(error) == reason, error
    else:
        raise AssertionError("accepted "+reason)


def replay(raw, program, i, failure):
    cpu, poll = GuardCPU(), JointPoll(raw)
    # Seed wrap boundaries for the publication, epoch, heartbeat and both
    # receipt counters. Native drive counters skip zero. AI2 can reach zero.
    cpu.put(r(STAGE), 65534)
    cpu.put(r(STAGE+1), 65535)
    cpu.put(r(STAGE+2), 65534)
    cpu.put(r(STAGE+11+3*i), 65535)
    poll.put(r(3624+i), 65535)
    poll.clock = 65534
    frames = []
    hz = SIM_HZ[i]
    main = (i, 7, 0, hz, 0, 0, hz)
    clear = (i, 0, 0, hz, 0, 0, hz)
    other = (i+3) % 4
    events = {
        1: (i, main), 2: (i, main),  # held, identical
        3: (i+4, (207,)),            # no new DONE edge for AI2
        5: (i+4, (TEST_VALUES[i],)),
        11: (other+4, None if failure else (TEST_VALUES[other],)),
        12: (i, main), 13: (i, main),  # replay the same buffer on held DONE
        21: (i, None),                # failed, no new value
        31: (i, clear), 33: (i+4, (TEST_VALUES[i]+1,)),
    }
    for t in range(41):
        slot, payload = events.get(t, (None, None))
        poll.bits["M", 1922] = t % 10 < 5
        poll.tick(t, slot, failed=slot is not None and payload is None, received=payload)
        cpu.bits.update(poll.bits)
        cpu.regs.update(poll.regs)
        cpu.set(M1924=t == 0)
        selector = poll.get(r(3080))
        cpu.trace.clear()
        image = cpu.run(program, START+timedelta(seconds=t//10))
        assert cpu.get(r(3080)) == selector
        if t == 12:
            assert poll.bits["M", 1744+i] and not cpu.bits["M", EDGE]
            assert poll.get(r(3624+i)) == 2 and cpu.get(r(STAGE+2)) == 0
        if t % 10:
            assert not cpu.trace and image == frames[-1]
        else:
            assert tuple(n for n, value in cpu.trace) == ORDER
            if frames:
                interrupted(frames[-1], cpu.trace)
            assert cpu.get(r(BEGIN)) == cpu.get(r(END)) == image[0] == image[-3]
            assert image == tuple(cpu.get(r(STAGE+j)) for j in range(COUNT))
            frames.append(image)
    assert not poll.transmissions and not cpu.transmissions
    first, good, suspect, quiet, fresh = frames
    assert first[:3] == (65535, 65535, 65535) and good[:3] == (0, 0, 65535)
    assert good[23] == 0 and good[71+i] == 1
    assert good[11+3*i:14+3*i] == (0, TEST_VALUES[i], 65535)
    ok = read(good, first, 1)
    assert ok.states[i] == i and ok.hz_tenths[i] == hz and ok.faults[i] == 7
    assert ok.pressure[i].raw == TEST_VALUES[i]
    assert suspect[2] == 0 and suspect[71+i] == 2
    assert suspect[11+3*other] == int(not failure)
    reject(suspect, good, 2, "reference")
    reject(quiet, good, 3, "reference")
    reject(quiet, quiet, 3, "publication sequence")
    silent = read(quiet, suspect, 3)
    assert not any(silent.pressure) and silent.faults == (None,)*4
    assert silent.hz_tenths == silent.states == (None,)*4
    recovered = read(fresh, quiet, 4)
    assert recovered.pressure[i].raw == TEST_VALUES[i]+1
    assert recovered.faults[i] == 0 and recovered.hz_tenths[i] == hz
    assert recovered.states[i] == i and fresh[71+i] == 3
    return len(frames)


def check(path):
    raw = checked(path, FULL)
    _, codes = indexed(raw)
    expected = [(short(k), v) for k, v in guard_plan()]
    start = list(codes).index(expected[0][0])
    saved = list(codes.items())[start:start+len(expected)]
    assert saved == expected and len(saved) == 12
    program = tuple(v for _, v in saved)
    assert (BEGIN, BANK, COUNT, END) == (3079, 3000, 78, 3078)
    edge_cases(codes, program)
    count = sum(replay(raw, program, i, failure) for i, failure in product(range(4), (False, True)))
    assert raw == path.read_bytes()
    print("four drives, held DONE after success and error, 8 false updates quarantined")
    print("8 recoveries, publications", count, "ordered markers and R3080 preserved")
    print("unfinished publications rejected", (count-8)*(COUNT+1))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("full", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("assertions required")
    check(args.full)

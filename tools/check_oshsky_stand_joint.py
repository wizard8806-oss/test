"""Replay the FULL diagnostic copy with synthetic inputs and in-memory FC03.

Only selected saved networks execute. Never run a bus worker. Drive inputs,
RUN coils, individual alarm contacts, map ID and calibrated clock are fixtures.
"""
from argparse import ArgumentParser
from datetime import timedelta
from pathlib import Path
from struct import unpack

from audit_oshsky_r1m import checked, indexed, short
from build_cascade_r10 import bit, r, w
from check_oshsky_stand_quad import BINARY, CLOCK, START, QuadCPU, gates
from oshsky_gateway_lab.drain_trials import request
from oshsky_gateway_lab.stand_joint import SIZE, decode, receive, wire
from oshsky_gateway_lab.zero_stream import ReadStream, Rejected
from prepare_oshsky_stand_joint import (BANK, CANDIDATE, COUNT, SIM_HZ, STAGE,
                                       STATUS_WORDS, TEST_VALUES, joint_plan)
from test_oshsky_r1q import PollCPU

FULL = "dc243e862b0a7c453e33f620471571dc15883ae008a36c085040eb248ab9c420"


class JointPoll(PollCPU):
    """Run the actual first-scan networks, including the longer copies."""
    clock = 0
    high = False

    def boot(self):
        self.bits["M", 1924] = True
        startup = [code for k, code in self.net.items() if "65.CNF001" <= k <= "65.CNF022"]
        assert len(startup) == 13
        for code in startup:
            self.execute(code)
        self.bits["M", 1924] = False
        self.execute(self.net["65.C001N006"])

    def execute(self, code):
        # The base harness supplies the tick before both groups. In the PDW
        # the heartbeat increments *between* I002 and CNF049 on the second edge.
        if code == self.net["65.I002"]:
            self.put(r(2840), self.clock)
        if code == self.net["65.CNF049"]:
            level = self.bits["M", 1922]
            if level and not self.high:
                self.clock = (self.clock + 1) & 65535
            self.high = level
            self.put(r(2840), self.clock)
        super().execute(code)


def compare_tables(source, raw):
    old, new = PollCPU(source), JointPoll(raw)
    assert old.rows == new.rows and old.regs == new.regs
    assert len(old.active()) == len(new.active()) == 10
    steps = 0
    for fill in (False, True):
        for cpu in (old, new):
            if fill:
                # A unique value in every source position exposes off-by-one
                # errors even if the actual descriptors contain identical words.
                for j in range(127):
                    cpu.regs["R", 5002+j] = 20000+j
                cpu.regs["R", 3778] = 65535
            cpu.boot()
        assert old.regs == new.regs
        if fill:
            assert old.regs["R", 3778] == 20000+16*7
            break
        for mask in range(16):
            for cpu in (old, new):
                cpu.boot()
                for i in range(4):
                    cpu.bits["M", 1748+i] = bool(mask & 1 << i)
            assert old.regs == new.regs
            for _ in range(10):
                for slot in (0, 1, 1, 2, 3, 4, 5, 6, 7, 8, 9):
                    for cpu in (old, new):
                        cpu.select(slot)
                    assert old.active() == new.active()
                    assert old.regs == new.regs and old.bits == new.bits
                    steps += 1
    assert not old.transmissions and not new.transmissions
    print("equivalent startup, overlap and schedule checks", steps)


class JointCPU(QuadCPU):
    def __init__(self):
        super().__init__()
        self.allowed = set(range(STAGE, STAGE+COUNT)) | set(range(BANK, BANK+COUNT))
        self.allowed.update((2306, 2550, 2551))
        self.guards = (STAGE-1, STAGE+COUNT, BANK-1, BANK+COUNT)
        for addr in self.guards:
            self.regs["R", addr] = 0x55aa
        self.set(R2329=27110, R2554=32)

    def execute(self, code):
        # 95.094..097 and 95.W005..029 pack the simulated contacts using
        # immediate subtraction with the borrow input open.
        if len(code) == 12 and code[2:6] == w(0x7fe8, 0xf664):
            contact, _, _, src, amount, dest = unpack(">6H", code)
            assert contact >> 12 == 4 and src == dest and src in (r(2306), r(2550), r(2551))
            if self.bits.get(self.contact(contact & 4095), False):
                self.put(dest, self.get(src)-amount)
            return
        super().execute(code)

    def bank(self):
        assert all(self.get(r(n)) == 0x55aa for n in self.guards)
        return tuple(self.get(r(BANK+i)) for i in range(COUNT))


def overlap_test(raw):
    # Negative control. The archived main edge qualifies the drive before
    # detecting a transition. If a worker could move the tag with DONE high,
    # that transition would not be another physical completion.
    for i in range(4):
        analogue = 4+(i+3) % 4
        for overlap in (False, True):
            cpu = JointPoll(raw)
            cpu.bits["M", 1922] = False
            cpu.tick(0)
            cpu.tick(1, analogue)
            assert cpu.get(r(3624+i)) == 0
            if overlap:
                # Change tag but provide no new payload or rising edge.
                cpu.tick(2, i)
                assert cpu.get(r(3624+i)) == 1
            else:
                cpu.tick(2)
                assert cpu.get(r(3624+i)) == 0
            cpu.tick(3)
            cpu.tick(4, i)
            assert cpu.get(r(3624+i)) == 1+int(overlap)
            assert not cpu.transmissions
    print("held DONE counterexample reproduced for four drives")


def joined(raw, codes):
    program = tuple(codes[short(k)] for k, _ in joint_plan())
    assert program == tuple(v for _, v in joint_plan())
    gates(codes, program)
    names = {short(k): n for n, k in enumerate(codes)}
    assert names["65.I002"] < names["95.A100"] < names["65.CNF049"] < names["95.SB001"]
    assert tuple(v for k, v in codes.items() if short(k) == "95.A100") == (
        bit("ORG", 1922) + w(0xf096, r(2840), 0x5feb),)
    selected = ({f"95.{n:03}" for n in range(93, 98)}
                | {f"95.W{n:03}" for n in range(3, 30)})
    pack = tuple(v for k, v in codes.items() if short(k) in selected)
    assert len(pack) == len(selected)
    cpu, poll = JointCPU(), JointPoll(raw)
    poll.clock = 65525  # cross zero near midnight
    stream = ReadStream()
    main = [0]*4
    ai = [0]*4
    counts = [0]*8
    previous = None
    frames = []
    for t in range(751):
        cycle, sec = t//30, t//10
        slot = (t//3) % 10 if t % 3 == 2 else None
        if 20 <= cycle < 22:
            slot = None  # no completion at all
        failure = slot is not None and slot < 8 and cycle in (2+2*slot, 3+2*slot)
        payload = None
        if slot is not None and slot < 8 and not failure:
            counts[slot] += 1
            i = slot % 4
            if slot < 4:
                hz = SIM_HZ[i]
                fault = 7 if i == 2 and 5 <= cycle < 12 else 0
                payload = (STATUS_WORDS[i], fault, 0, hz, 0, 0, hz)
            else:
                payload = (TEST_VALUES[i],)
        poll.bits["M", 1922] = t%10 < 5
        poll.tick(t, slot, failed=failure, received=payload)
        cpu.bits.update(poll.bits)
        cpu.regs.update(poll.regs)
        cpu.set(M1924=t == 0)
        run, alarms = sec%16, 1 << (sec%24)
        for i in range(4):
            cpu.bits["Y", i+1] = bool(run & (1 << i))
        for i in range(25):
            cpu.bits["M", 1550+i] = i == 24 or bool(alarms & (1 << i))
        row = cpu.run(pack+program, START+timedelta(seconds=sec))
        if t%10:
            assert row == frames[-1]
            continue
        frames.append(row)
        query = request(SIZE)
        now = 1000*sec
        assert stream.request(query, now) == query
        packet = wire(row)
        split = 1 + 17*sec % (SIZE-1)
        assert stream.reply(packet[:split], now+10) is None
        assert stream.reply(packet[split:], now+500) == packet
        block = decode(packet, convention=BINARY)
        reg = block.registers
        assert block.revision == 1+sec and block.epoch == 1
        assert reg[2840] == reg[3611] == (65526+sec) % 65536
        assert reg[2508] == (reg[3611]-1) % 65536
        assert list(row[71:75])+list(row[11:23:3]) == counts
        if previous:
            got = receive(packet, previous, convention=BINARY, trust=CLOCK, now=now+500)
            assert (got.run_mask, got.alarms) == (run, alarms)
            for i in range(4):
                updated = row[71+i] != frames[-2][71+i]
                changed = row[11+i*3] != frames[-2][11+i*3]
                assert (got.pressure[i] is not None) == changed
                if changed:
                    assert got.pressure[i].raw == TEST_VALUES[i]
                    ai[i] += 1
                assert got.hz_tenths[i] == (SIM_HZ[i] if updated else None)
                assert got.states[i] == (STATUS_WORDS[i] if updated else None)
                assert got.faults[i] == (reg[3612+i] if updated else None)
                if updated:
                    main[i] += 1
            for first, second, clock in [(packet, packet, now+500), (previous, packet, now+500),
                                         (packet, previous, now+13000)]:
                try:
                    receive(first, second, convention=BINARY, trust=CLOCK, now=clock)
                except Rejected:
                    pass
                else:
                    raise AssertionError("repeated, reversed or late image accepted")
        previous = packet
    # One real layout per completed synthetic round. This is a second reader
    # of the recorded frames in memory, not a second connection.
    complete = 0
    for cycle in range(25):
        start, end = cycle*3, cycle*3+3
        got = receive(wire(frames[end]), wire(frames[start]), convention=BINARY,
                      trust=CLOCK, now=end*1000+500)
        assert (got.run_mask, got.alarms) == (end % 16, 1 << (end % 24))
        lost = (cycle-2)//2 if 2 <= cycle < 18 else None
        available = cycle not in (20, 21)
        for i in range(4):
            main_ok = available and lost != i
            ai_ok = available and lost != i+4
            assert got.hz_tenths[i] == (SIM_HZ[i] if main_ok else None)
            assert got.states[i] == (STATUS_WORDS[i] if main_ok else None)
            fault = 7 if i == 2 and 5 <= cycle < 12 else 0
            assert got.faults[i] == (fault if main_ok else None)
            assert (got.pressure[i] is not None) == ai_ok
            if ai_ok:
                assert got.pressure[i].raw == TEST_VALUES[i]
        complete += int(all(got.pressure) and None not in got.hz_tenths)
    assert complete == 7
    print("three-second rounds", cycle+1, "complete", complete, "partial 16, silent 2")
    assert not poll.transmissions and not cpu.transmissions
    assert counts == main+ai == [21]*8
    assert frames[18][61] == 7 and frames[-1][61] == 0
    assert all(frames[60][11:23] == row[11:23] and frames[60][71:75] == row[71:75]
               for row in frames[61:67])
    assert frames[1][31] == 1 and frames[1][34] == 0 and frames[1][44] == 1
    print("scans", t+1, "frames", len(frames), "main", main, "AI2", ai)
    print("rejected", 3*(len(frames)-1), "RUN with zero Hz, 24 alarms, fault and recovery, no DONE OK")


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("full", type=Path)
    args = p.parse_args()
    if not __debug__:
        p.error("assertions required")
    source, raw = checked(args.archive, CANDIDATE), checked(args.full, FULL)
    compare_tables(source, raw)
    overlap_test(raw)
    joined(raw, indexed(raw)[1])
    assert source == args.archive.read_bytes() and raw == args.full.read_bytes()

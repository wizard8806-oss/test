"""Exercise the saved FULL pressure networks and simulated FC03 in memory only.

Never executes a physical bus instruction. Requires the pinned private copy.
Each analogue response or failure is injected at the completion boundary.
"""
from argparse import ArgumentParser
from datetime import timedelta
from itertools import product
from pathlib import Path
from struct import unpack

from audit_oshsky_r1m import checked, indexed, short
from build_cascade_r10 import bit, r, w
from check_oshsky_stand_block import START, StandCPU
from oshsky_gateway_lab.drain_trials import request
from oshsky_gateway_lab.stand_quad import SIZE, decode, receive, wire
from oshsky_gateway_lab.stand_rtc import Format
from oshsky_gateway_lab.station_rtc import Trust, millis
from oshsky_gateway_lab.zero_stream import ReadStream, Rejected
from prepare_oshsky_stand_quad import BANK, COUNT, INPUTS, STAGE, TEST_VALUES, quad_plan
from test_oshsky_r1q import PollCPU
from validate_oshsky_stop4_capture import CPU

FULL = "72bfe9e5ac2b32160675d3abb3c191c9b43ef46a781594e1f5a864b0a495f256"
BINARY = Format("binary", 7)
CLOCK = Trust(1, 180, millis(START, 180), 0, 250, 0, 180000)
BASES = tuple(STAGE+i for i in range(11, 23, 3))


class QuadCPU(StandCPU):
    """Emulate TU as an independent physical edge for each capture network."""
    set = CPU.set

    def __init__(self):
        super().__init__()
        self.allowed = set(range(STAGE, STAGE+COUNT)) | set(range(BANK, BANK+COUNT))
        self.guards = (STAGE-1, STAGE+COUNT, BANK-1, BANK+COUNT)
        for addr in self.guards:
            self.regs["R", addr] = 0x55aa
        self.bits["M", 1954] = True

    def execute(self, code):
        if not code.startswith(w(0xe000) + bit("ORG", 602) + w(0xcffb)):
            return super().execute(code)
        op, addr = unpack(">HH", code[-4:])
        assert op == 0xf496 and addr in tuple(map(r, BASES))
        done = self.bits["M", 602]
        self.bits["M", 602] = done and not self.edges.get(addr, False)
        self.edges[addr] = done
        super().execute(code[2:4] + code[6:-4] + bit("OUT", 0))
        if self.bits.pop(("M", 0)):
            self.put(addr, self.get(addr)+1)
        self.bits["M", 602] = done

    def bank(self):
        assert all(self.get(r(n)) == 0x55aa for n in self.guards)
        return tuple(self.get(r(BANK+i)) for i in range(COUNT))


def gates(codes, program):
    # Run the original completion coil before the added capture for each drive.
    cpu = QuadCPU()
    checks = 0
    for i, base in enumerate(BASES):
        pulse, = (v for k, v in codes.items() if short(k) == f"65.{19+3*i}")
        for done, err, boot, slot, tag, held in product(
                (False, True), (False, True), (False, True), range(10),
                (259, 515, 771, 1027, 256*(1+i)+6), (False, True)):
            cpu.set(M602=done, M601=err, M1924=boot, D300=slot, D301=tag)
            cpu.set(**{f"D{n}": v for n, v in zip(INPUTS, TEST_VALUES, strict=True)})
            cpu.edges[r(base)] = held
            cpu.put(r(STAGE), 12)
            for j, value in enumerate((65535, 320, 10)):
                cpu.put(r(base+j), value)
            cpu.execute(pulse)
            cpu.execute(program[2+i])
            yes = done and not (held or err or boot) and slot == i+4 and tag == (i+1)*256+3
            expected = (0, TEST_VALUES[i], 12) if yes else (65535, 320, 10)
            assert tuple(cpu.get(r(base+j)) for j in range(3)) == expected
            checks += 1
    print("gate cases", checks)


def replay(raw, program):
    cpu, poll = QuadCPU(), PollCPU(raw)
    samples = [(0, 0, 0)]*4
    delivered = [0]*4
    packets, stream = [], ReadStream()
    for t in range(601):
        # 20 ten-row rounds, 300 ms per row. Complete losses of each drive's
        # AI2 for two rounds, followed by two rounds with no AI2 replies.
        slot = (t//3) % 10 if t % 3 == 2 else None
        sec, cycle = t//10, t//30
        i = slot-4 if slot is not None and 4 <= slot <= 7 else None
        word = None
        if i is not None:
            assert poll.active()[slot] == (i+1, 1, 1, 13, INPUTS[i], 4, 4111)
            if cycle not in (2+3*i, 3+3*i, 15, 16):
                word = 345 if cycle in (13, 14) else TEST_VALUES[i]
                count = samples[i][0]+1
                samples[i] = count, word, sec+1
        poll.tick(t, slot, failed=i is not None and word is None,
                  received=(word,) if word is not None else None)
        cpu.regs.update(poll.regs)
        cpu.bits.update(poll.bits)
        cpu.set(M1922=t%10 < 5, M1924=t == 0)
        row = cpu.run(program, START+timedelta(seconds=sec))
        if t % 10:
            assert row == packets[-1].words
            continue
        # The drain_trials address belongs solely to an in-memory fixture.
        # Route each of the 61 reads through a single synthetic RTU session.
        query, offset = request(SIZE), sec*1000
        assert stream.request(query[:4], offset) is None
        assert stream.request(query[4:], offset+1) == query
        frozen = wire(tuple(cpu.bank()))
        cut = 1 + sec % (SIZE-1)
        assert stream.reply(frozen[:cut], offset+10) is None
        data = stream.reply(frozen[cut:], offset+500)
        assert data == frozen
        current = decode(data, convention=BINARY)
        assert current.revision == sec+1 and current.epoch == 1
        assert current.stamp == START+timedelta(seconds=sec)
        assert current.samples == tuple(samples)
        if packets:
            before = packets[-1]
            receipts = receive(data, wire(before.words), convention=BINARY, trust=CLOCK,
                               now=1000*sec+500)
            for k, record in enumerate(receipts):
                if samples[k] == before.samples[k]:
                    assert record is None
                else:
                    assert record.channel == k+1
                    assert (record.count, record.raw, record.tick) == samples[k]
                    assert record.hundredths_bar == (samples[k][1]-200)*2
                    delivered[k] += 1
        packets.append(current)
    assert delivered == [16]*4
    assert not poll.transmissions and not cpu.transmissions
    assert cpu.allowed-cpu.seen == {STAGE+1}
    print("scans", t+1, "publications", len(packets), "delivered", delivered)
    for at in range(1, len(packets)):
        for delay in (5000, 13200):
            try:
                receive(wire(packets[at].words), wire(packets[at-1].words),
                        convention=BINARY, trust=CLOCK, now=1000*at+delay)
            except Rejected as exc:
                assert "possibly late" in str(exc)
            else:
                raise AssertionError("late frame")
    print("delayed frames rejected", 2*(len(packets)-1))


def between_scans(codes, program):
    """Five completions within one second. Check the last sample per drive."""
    pulse = tuple(body for k, body in codes.items()
                  if short(k) in {"65.19", "65.22", "65.25", "65.28"})
    assert len(pulse) == 4
    cpu = QuadCPU()
    cpu.set(M602=False, M601=False, M1924=True, M1922=True)
    old = cpu.run(program, START)
    cpu.set(M1924=False, M1922=False)
    for i, value in ((3, 300), (1, 310), (0, 320), (2, 330), (1, 340)):
        cpu.set(D300=4+i, D301=(i+1)*256+3, **{f"D{INPUTS[i]}": value})
        for done in (False, True, True):
            cpu.set(M602=done)
            assert cpu.run(pulse+program, START) == old
    cpu.set(M602=False, M1922=True)
    new = cpu.run(pulse+program, START+timedelta(seconds=1))
    got = receive(wire(new), wire(old), convention=BINARY, trust=CLOCK, now=1500)
    assert [(x.count, x.raw, x.tick) for x in got] == [
        (1, 320, 1), (2, 340, 1), (1, 330, 1), (1, 300, 1)]
    # A new block with unchanged channels must not refresh their timestamps.
    cpu.set(M1922=False)
    cpu.run(program, START+timedelta(seconds=1))
    cpu.set(M1922=True)
    quiet = cpu.run(program, START+timedelta(seconds=2))
    assert quiet[11:23] == new[11:23]
    assert receive(wire(quiet), wire(new), convention=BINARY,
                   trust=CLOCK, now=2500) == (None,)*4
    print("five completions, four latest samples, then no refresh")


def wrap(program):
    cpu = QuadCPU()
    cpu.set(M1922=False, M1924=False, M602=False)
    cpu.put(r(STAGE), 65535)
    cpu.put(r(STAGE+1), 65535)
    cpu.put(r(STAGE+2), 1)
    old = cpu.run(program, START)
    assert old[:3] == (65535, 65535, 1)
    cpu.set(M1922=True)
    now = cpu.run(program, START+timedelta(seconds=1))
    assert now[:3] == (0, 0, 1)
    assert receive(wire(now), wire(old), convention=BINARY,
                   trust=CLOCK, now=1500) == (None,)*4
    cpu.set(M1922=False, M1924=True)
    new = cpu.run(program, START+timedelta(seconds=2))
    assert new[:3] == (0, 0, 2)
    try:
        receive(wire(new), wire(now), convention=BINARY, trust=CLOCK, now=2500)
    except Rejected as exc:
        assert "reference" in str(exc)
    else:
        raise AssertionError("restart")
    print("publication wrap and boot checked")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("assertions required")
    raw = checked(args.project, FULL)
    _, codes = indexed(raw)
    program = tuple(codes[short(k)] for k, _ in quad_plan())
    assert program == tuple(v for _, v in quad_plan())
    gates(codes, program)
    between_scans(codes, program)
    wrap(program)
    replay(raw, program)
    assert raw == args.project.read_bytes()

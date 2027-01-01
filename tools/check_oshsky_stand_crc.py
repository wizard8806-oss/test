"""Replay selected networks of the one-request FULL copy in memory only.

The serial worker is never invoked. The per-scan model explicitly implements
the two checksum operations and compares the stored words to a separate
receiver. Verify the checksum convention independently in SoftFBs.
"""
from argparse import ArgumentParser
from datetime import timedelta
from pathlib import Path
from struct import pack

from audit_oshsky_r1m import checked, indexed, short
from build_cascade_r10 import bit, mov, r, w
from check_oshsky_stand_guard import GuardCPU, edge_cases
from check_oshsky_stand_joint import BINARY, CLOCK, START
from compact_oshsky_stand_boot import CompactPoll
from oshsky_gateway_lab import stand_crc as lab
from oshsky_gateway_lab.drain_trials import framed
from oshsky_gateway_lab.zero_stream import ReadStream, Rejected, crc16
from prepare_oshsky_stand_crc import BANK, BODY, BYTES, LENGTH, SCRATCH, STAGE, crc_plan
from prepare_oshsky_stand_joint import SIM_HZ, STATUS_WORDS, TEST_VALUES


FULL = "6f1e4cce667f93a495d28e6f661c02761b05a72d4c8dd5b33c03723529f94cba"
PROFILE = lab.Profile.CRC16
QUERY = framed(pack(">BBHH", 1, 3, BANK, LENGTH))


class Publisher(GuardCPU):
    def __init__(self):
        super().__init__()
        self.allowed.update(range(SCRATCH, SCRATCH+BYTES))
        self.allowed.update((STAGE+BODY, STAGE+BODY+1))
        self.guards = (STAGE-1, STAGE+LENGTH, BANK-1, SCRATCH-1, SCRATCH+BYTES)
        for address in self.guards:
            self.regs["R", address] = 0x55aa
        self.calls = 0
        self.skip = None

    def bank(self):
        assert all(self.get(r(k)) == 0x55aa for k in self.guards)
        return tuple(self.get(r(k)) for k in range(BANK, BANK+LENGTH))

    def execute(self, code):
        if code[-8:-6] != w(0xf575):
            return super().execute(code)
        # Use the actual saved gate. The last three instructions are
        # MOV invalid, BDIST into temporary words, CRC16 into two words.
        assert code[-22:] == (mov(r(STAGE+BODY), 65535) +
                              w(0xf578, BYTES, r(STAGE), r(SCRATCH),
                                0xf575, BYTES, r(SCRATCH), r(STAGE+BODY)))
        assert ("M", 0) not in self.bits
        super().execute(code[:-22]+bit("OUT", 0))
        if not self.bits.pop(("M", 0)):
            return
        self.calls += 1
        self.put(r(STAGE+BODY), 65535)
        if self.skip != "distribution":
            for i in range(BODY):
                value = self.get(r(STAGE+i))
                self.put(r(SCRATCH+2*i), value >> 8)
                self.put(r(SCRATCH+2*i+1), value & 255)
        if self.skip != "checksum":
            value = crc16(bytes(self.get(r(SCRATCH+i)) & 255 for i in range(BYTES)))
            self.put(r(STAGE+BODY), value & 255)
            self.put(r(STAGE+BODY+1), value >> 8)


def replay(raw, program, skip=None):
    cpu, poll, stream = Publisher(), CompactPoll(raw), ReadStream()
    previous = None
    frames = received = 0
    for t in range(751):
        sec, cycle = t//10, t//30
        slot = (t//3) % 10 if t % 3 == 2 and cycle not in (20, 21) else None
        error = slot is not None and slot < 8 and cycle in (2+2*slot, 3+2*slot)
        payload = None
        if slot is not None and slot < 8 and not error:
            i = slot % 4
            if slot >= 4:
                payload = (TEST_VALUES[i],)
            else:
                fault = 7 if i == 2 and 5 <= cycle < 12 else 0
                payload = (STATUS_WORDS[i], fault, 0, SIM_HZ[i], 0, 0, SIM_HZ[i])
        poll.bits["M", 1922] = t % 10 < 5
        poll.tick(t, slot, failed=error, received=payload)
        cpu.bits.update(poll.bits)
        cpu.regs.update(poll.regs)
        cpu.set(M1922=t%10 < 5, M1924=t == 0)
        selector = cpu.get(r(3080))
        cpu.trace.clear()
        cpu.skip = skip if sec == 2 else None
        row = cpu.run(program, START+timedelta(seconds=sec))
        assert cpu.get(r(3080)) == selector and cpu.calls == sec+1
        assert not cpu.transmissions and not poll.transmissions
        if t % 10:
            assert not cpu.trace and row == last
            continue
        last = row
        assert tuple(k for k, _ in cpu.trace) == tuple(range(BANK, BANK+LENGTH))
        assert row == tuple(cpu.get(r(STAGE+i)) for i in range(LENGTH))
        image = lab.WORDS.pack(*row)
        offset = sec*1000
        assert stream.request(QUERY, offset) == QUERY
        frame = stream.reply(lab.reply(image), offset+500)
        frames += 1
        if cpu.skip:
            try:
                lab.checked(frame, PROFILE)
            except Rejected as exc:
                assert str(exc).startswith("source")
                return
            raise AssertionError("bad checksum accepted")
        assert image == lab.publish(row[:BODY], PROFILE)
        if previous:
            got = lab.receive(frame, previous, profile=PROFILE,
                              convention=BINARY, trust=CLOCK, now=offset+500)
            received += 1
            if sec in (61, 62, 63, 64, 65, 66):
                assert not any(got.pressure)
                assert got.hz_tenths == got.states == got.faults == (None,)*4
        previous = frame
    assert skip is None and (frames, received) == (76, 75)
    print("751 scans, 76 single FC03 exchanges, 75 comparisons, no bus worker")


def check(path):
    raw = checked(path, FULL)
    _, codes = indexed(raw)
    expected = [(short(label), body) for label, body in crc_plan()]
    start = list(codes).index(expected[0][0])
    assert list(codes.items())[start:start+len(expected)] == expected
    program = tuple(code for _, code in expected)
    edge_cases(codes, program)
    for skip in (None, "distribution", "checksum"):
        replay(raw, program, skip)
    assert raw == path.read_bytes()
    print("two simulated calculation failures rejected")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("full", type=Path)
    check(parser.parse_args().full)

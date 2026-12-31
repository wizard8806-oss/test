"""Replay the private Stand pressure slice using injected completion signals.

No full drive, sensor, serial communication, timers or PLC connections. Use
only the exact pinned offline copy. The clock and its calibration are synthetic.
"""
from argparse import ArgumentParser
from datetime import timedelta
from hashlib import sha256
from itertools import product
from pathlib import Path
from struct import unpack

from audit_oshsky_r1m import indexed, short
from build_cascade_r10 import bit, d, r, w
from check_oshsky_stand_block import START, StandCPU
from oshsky_gateway_lab.drain_trials import framed
from oshsky_gateway_lab.stand_pressure import HEADER, WORDS, receive
from oshsky_gateway_lab.stand_rtc import Format
from oshsky_gateway_lab.station_rtc import Trust, millis
from oshsky_gateway_lab.zero_stream import Rejected
from prepare_oshsky_stand_pressure import BANK, COUNT, SAMPLE, STAGE, build, pressure_plan
from validate_oshsky_stop4_capture import CPU

CLOCK = Trust(1, 180, millis(START, 180), 0, 250, 0, 180000)
BINARY = Format("binary", 7)


class PressureCPU(StandCPU):
    set = CPU.set

    def __init__(self):
        super().__init__()
        self.allowed = set(range(STAGE, STAGE+COUNT)) | set(range(BANK, BANK+COUNT))
        self.allowed.update((101, 120, 121, 122, 123, 130, 132, 2302, 2303, 2308, 2840, 3611))
        self.set(M1954=True, R2329=27110, R2554=32)
        self.guards = (STAGE-1, STAGE+COUNT, BANK-1, BANK+COUNT)
        for n in self.guards:
            self.regs["R", n] = 0x55aa

    def execute(self, code):
        if code.startswith(w(0xe000) + bit("ORG", 602) + w(0xcffb)):
            # Separate TU memory per instruction. Evaluate each on every scan,
            # including the first one and rejected completions.
            inc, addr = unpack(">HH", code[-4:])
            assert inc == 0xf496 and addr in (r(STAGE+3), r(STAGE+4))
            done = self.bits["M", 602]
            self.bits["M", 602] = done and not self.edges.get(addr, False)
            self.edges[addr] = done
            super().execute(code[2:4] + code[6:-4] + bit("OUT", 0))
            if self.bits.pop(("M", 0)):
                self.put(addr, self.get(addr)+1)
            self.bits["M", 602] = done
        elif code[-10:-8] == w(0x7fe8) and code[-8:-6] in (w(0xf664), w(0xf666)):
            op, src, arg, dest = unpack(">4H", code[-8:])
            assert (src, arg, dest) in ((d(212), 200, r(120)), (d(216), 200, r(122)),
                                        (r(120), 2, r(120)), (r(122), 2, r(122)))
            super().execute(code[:-10] + bit("OUT", 0))
            if self.bits.pop(("M", 0)):
                x = self.get(src)
                self.put(dest, x-arg if op == 0xf664 else x*arg)
        else:
            super().execute(code)

    def bank(self):
        assert all(self.get(r(n)) == 0x55aa for n in self.guards)
        return tuple(self.get(r(BANK+i)) for i in range(COUNT))

    def scan(self, program, t, *, high=True, boot=False, ch=0, slot=None,
             error=False, tag=None, **values):
        self.set(M1922=high, M1924=boot, M602=bool(ch), M601=error,
                 D300=slot if slot is not None else ch+3,
                 D301=tag if tag is not None else 256*ch+3, **values)
        return self.run(program, START+timedelta(seconds=t))


def selection(raw):
    _, codes = indexed(raw)
    names = {"10.01", "10.02", "95.087", "95.088", "95.089", "95.103",
             "65.22", "65.31", "65.32", "95.A100", "65.CNF049"}
    names.update(f"65.{n:02}" for n in (*range(5, 9), *range(13, 20)))
    names.update(f"65.P{i}{letter}" for i in (1, 2) for letter in "ABCDEF")
    names.update(short(k) for k, _ in pressure_plan())
    net = {}
    for key, body in codes.items():
        name = short(key)
        if name in names and not key.endswith("#2"):
            if name == "95.A100":
                assert body == bytes.fromhex("4f92f09620305feb")
                body = body[:-2]
            assert name not in net
            net[name] = body
    assert set(net) == names
    return net


def gates(net):
    cpu = PressureCPU()
    checks = 0
    for ch, (raw, tick) in enumerate(SAMPLE, 1):
        cnt = r(STAGE+2+ch)
        for done, err, boot, slot, tag, last in product(
                (False, True), (False, True), (False, True), range(10),
                (259, 515, 262, 771), (False, True)):
            cpu.set(M602=done, M601=err, M1924=boot, D300=slot, D301=tag,
                    R2840=65534, D212=330, D216=357)
            cpu.edges[cnt] = last
            cpu.put(cnt, 65535)
            cpu.put(r(STAGE+raw), 0)
            cpu.put(r(STAGE+tick), 0)
            cpu.execute(net[f"65.{16+3*ch}"])
            cpu.execute(net[f"95.SB00{2+ch}"])
            good = done and not (last or err or boot) and slot == ch+3 and tag == 256*ch+3
            actual = cpu.get(cnt), cpu.get(r(STAGE+raw)), cpu.get(r(STAGE+tick))
            assert actual == ((0, (330, 357)[ch-1], 65534) if good else (65535, 0, 0))
            checks += 1
    return checks


def wire(row):
    return framed(HEADER + WORDS.pack(*row))


def change(row, index, value):
    return row[:index] + (value,) + row[index+1:]


def replay(net):
    program = tuple(net.values())
    positive = negative = 0

    def check(old, new, when, want=None, *, packet=None):
        nonlocal positive, negative
        try:
            value = receive(wire(new) if packet is None else packet, wire(old),
                            convention=BINARY, trust=CLOCK, now=when)
        except Rejected:
            assert want is None
            negative += 1
        else:
            assert want == (value.channel, value.raw, value.hundredths_bar), value
            positive += 1
            return value

    def pair(ch, x, y, **extra):
        # Establish a route and a selected sensor, then generate two receipts.
        cpu = PressureCPU()
        cpu.set(**extra)
        word = f"D{208+4*ch}"
        cpu.scan(program, 0, boot=True)
        cpu.scan(program, 0, high=False, ch=ch, **{word: x})
        old = cpu.scan(program, 1)
        cpu.scan(program, 1, high=False)
        new = cpu.scan(program, 2, ch=ch, **{word: y})
        return cpu, old, new

    for ch in (1, 2):
        for raw in range(200, 1001):
            _, old, new = pair(ch, 330, raw)
            result = check(old, new, 2500, (ch, raw, 2*(raw-200)))
            assert result.panel_raw == 260 and result.upper_ms == 1749
        for raw in (0, 150, 151, 199, 1001, 65535):
            _, old, new = pair(ch, 330, raw)
            check(old, new, 2500)
        cpu, old, new = pair(ch, 330, 330)
        k = 2+ch
        assert new[k] == old[k]+1 and new[15] == old[15] == 260
        # Two valid completions of an unchanging input are accepted. A drive
        # returning cached data with identical status produces the same bytes.
        check(old, new, 2500, (ch, 330, 260))
        check(new, new, 2600)
        check(new, old, 2600)
        check(old, new, 4750)
        check(old, new, 15000)
        first, tick = SAMPLE[ch-1]
        for i, invalid in ((k, old[k]), (k, 0), (k, old[k]+32768), (tick, 4),
                           (tick, 1), (16, 0), (21, 3), (21, 0), (5, 0),
                           (60, 2), (83, 2), (14, 0), (6, 35)):
            check(old, change(new, i, invalid), 2500)
        for event in (dict(ch=ch), dict(ch=ch, error=True), dict(ch=ch, slot=1),
                      dict(ch=ch, tag=262), dict(ch=ch, tag=515 if ch == 1 else 259),
                      dict(ch=ch, boot=True), dict(ch=0)):
            # Changing qualifiers during a held DONE is never a new event.
            nxt = cpu.scan(program, 3, **event)
            assert nxt[k] == new[k] and nxt[first] == 330 and nxt[tick] == new[tick]
            check(new, nxt, 3500)
            cpu.scan(program, 3, high=False, **event)
        for bad in (dict(error=True), dict(slot=0), dict(tag=771)):
            cpu, _, before = pair(ch, 330, 330)
            cpu.scan(program, 2, high=False)
            bad_row = cpu.scan(program, 3, ch=ch, **bad)
            assert bad_row[k] == before[k]
            cpu.scan(program, 3, high=False, ch=ch)
            recovered = cpu.scan(program, 4, ch=ch)
            assert recovered[k] == before[k]
            check(before, recovered, 4500)
        # Check wrap of both the count and the 16-bit time, plus carry of
        # the independent revision. The test initializes virtual RAM only.
        cpu, old, new = pair(ch, 330, 357, R2840=65533,
                             **{f"R{STAGE}": 65533, f"R{STAGE+k}": 65534})
        assert old[k] == old[13] == 65535 and new[k] == new[13] == 0
        assert new[:2] == (0, 1) and new[tick] == 0
        check(old, new, 2500, (ch, 357, 314))
    _, a, a1 = pair(1, 330, 330)
    cpu, b, b1 = pair(1, 330, 340)
    # Same contents in every old field, including the count. The old HMI
    # word is still 260 while the last captured value now represents 280.
    assert a == b and a1[:77]+a1[-3:] == b1[:77]+b1[-3:]
    assert a1[77] == 330 and b1[77] == 340 and a1[15] == b1[15] == 260
    check(b, b1, 2500, (1, 340, 280))
    # Quiescent gap, selected source moves from 1 to 2 and both clocks advance.
    cpu.scan(program, 2, high=False)
    switched = cpu.scan(program, 3, ch=2, M610=False, D216=357)
    assert switched[21] == 2 and switched[15] == 280 and switched[79] == 357
    check(b1, switched, 3500)
    cpu.scan(program, 3, high=False)
    stable = cpu.scan(program, 4, ch=2, D216=357)
    check(switched, stable, 4500, (2, 357, 314))
    cpu.scan(program, 4, high=False)
    restarted = cpu.scan(program, 5, boot=True, ch=2)
    assert restarted[2] == 2 and restarted[4] == stable[4]
    check(stable, restarted, 5500)

    # Identical completed data at a low clock level may be published on
    # the next tick. Check both sides of the strict 5 s upper bound.
    cpu, _, previous = pair(2, 330, 330)
    cpu.scan(program, 2, high=False)
    assert cpu.scan(program, 2, high=False, ch=2, D216=333) == previous
    for t in (3, 4, 5):
        current = cpu.scan(program, t)
        cpu.scan(program, t, high=False)
    assert current[80] == previous[13] and current[4] == previous[4]+1
    assert check(previous, current, 5750, (2, 333, 266)).upper_ms == 4999
    check(previous, current, 5751)
    # Frame length, trailing bytes, old layout and every one-bit corruption.
    packet = wire(b1)
    for bad in (packet[:-1], b"\x00"+packet, packet+b"\x00",
                framed(bytes((1, 3, 160)) + packet[3:157] + packet[-8:-2])):
        check(b, b1, 2500, packet=bad)
    for i in range(len(packet)*8):
        corrupt = bytearray(packet)
        corrupt[i//8] ^= 1 << (i % 8)
        check(b, b1, 2500, packet=bytes(corrupt))
    return positive, negative


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions must be enabled")
    parser = ArgumentParser(description=__doc__)
    for path in ("pdw", "skm", "prototype", "candidate"):
        parser.add_argument(path, type=Path)
    args = parser.parse_args()
    saved = args.candidate.read_bytes()
    if saved != build(args.pdw, args.skm, args.prototype):
        raise ValueError("Test only the exact rebuilt copy")
    net = selection(saved)
    print("SHA256", sha256(saved).hexdigest())
    print("networks", len(net), "gates", gates(net))
    yes, no = replay(net)
    print("received", yes, "rejected", no)
    assert args.candidate.read_bytes() == saved

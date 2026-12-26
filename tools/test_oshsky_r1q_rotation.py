"""Replay the saved Oshsky runtime counters, rotation and queue in memory.

python -B tools/test_oshsky_r1q_rotation.py r1m.pdw r1q.pdw

Isolated rotation takes RUN and stopping as inputs. The coupled checks
use synthetic bus results and saved RUN gates with a fixed load request.
One pass advances enabled timers by one artificial tick. No I/O, motor
model, real-time guarantees, complete PLC scan or automatic restart test.
"""
from copy import deepcopy
from itertools import permutations
from pathlib import Path
from struct import pack
import sys

from audit_oshsky_r1m import PDW, checked, dependencies, indexed, refs
from audit_oshsky_remote_writers import bus_audit, decode
from prepare_oshsky_r1q import CANDIDATE
from test_oshsky_r1q_protection import Bench, GATES
from validate_oshsky_stop4_capture import TableCPU
from validate_three_pump_pdw_candidate import Machine as Logic


PUMPS = range(1, 5)
RANK = (462, 464, 468, 472)
MINUTES = (14130, 13787, 13462, 12)  # test fixture, no live values


def double(m, src):
    value = m.get(src) + (m.get(src+2) << 16)
    assert value < 2**31, 'Only nonnegative signed minute totals are covered'
    return value


def wires(m):
    # Extra horizontal and stack links in the saved slice.
    for address in (0xfe2, 0xfe3, 0xfe5, 0xfec):
        m.bits[m.contact(address)] = True


def rung(body):
    """Adapt only the additional instruction shapes in this SHA-pinned slice."""
    for ins in decode(body):
        op, a = ins['opcode'], ins['args']
        pos = 2 * ins['offset']
        if op == 0xfd81:
            assert pos + 6 == len(body)
            return lambda m: TableCPU.execute(m, body)
        if op == 0xe000:
            assert pos == 0 and len(body) == 6
            def rising(m):
                src, dst = [m.contact(int.from_bytes(body[i:i+2], 'big') & 4095)
                            for i in (2, 4)]
                assert (src, dst) == (('M', 421), ('M', 420))
                level = m.bits[src]
                m.bits[dst] = level and not m.edges.get(src, False)
                m.edges[src] = level
            return rising
        if op == 0xf663:  # DR += 1 with open carry input
            assert pos == 6 and len(body) == 20
            assert a == [0, 0, a[2], 0, 1, a[2]]
            assert a[2] in range(0x1b30, 0x1b40, 4)
            pump = 1 + (a[2] - 0x1b30) // 4
            assert body[:pos] == pack('>3H', 0x49b4, 0x8100+pump, 0x7fe8)
            def increment(m):
                if m.bits['M', 420] and m.bits.get(('Y', pump)):
                    value = double(m, a[2]) + 1
                    m.put(a[2], value)
                    m.put(a[2]+2, value >> 16)
            return increment
        if op == 0xf664:  # one-word S - (-1), subject to the saved contacts
            assert a == [a[0], 65535, a[0]] and pos + 8 == len(body)
            assert body[pos-2:pos] == pack('>H', 0x7fe8)
            def elapsed(m):
                value = (m.get(a[0]) - a[1]) & 65535
                Logic.execute(m, body[:pos-2] + pack('>3H', 0xf5ac, value, a[2]))
            return elapsed
        if op == 0xf4ad:  # non-overlapping double MOV, same enable for both halves
            mode, src, dst = a
            assert mode == 0 and abs(dst-src) >= 4
            pair = pack('>6H', 0xf4ac, src, dst, 0xf4ac, src+2, dst+2)
            return rung(body[:pos] + pair + body[pos+8:])
        if op in (0xf66a, 0xf46b):  # FUN17 outputs a=b and a<b respectively
            assert body[pos-2:pos] == pack('>H', 0x7fe8)
            output, coil = [int.from_bytes(body[i:i+2], 'big')
                            for i in (len(body)-4, len(body)-2)]
            assert coil >> 12 == 12 and pos + 2 * (len(a)+1) + 4 == len(body)
            if op == 0xf66a:
                assert output == 0x6ffc and a[1:] == [1, 0]
            else:
                assert output == 0x6ffe and a[:2] == [0, 0] and a[3] == 0
            def compare(m):
                # Use the native contact prefix as EN, then gate the same coil.
                Logic.execute(m, body[:pos-2] + body[-2:])
                key = m.contact(coil & 4095)
                if m.bits[key]:
                    m.bits[key] = (m.get(a[0]) == a[1] if op == 0xf66a else
                                   double(m, a[2]) < double(m, a[4]))
            return compare
    return lambda m: Logic.execute(m, body)


class Rotation(TableCPU):
    def __init__(self, program, minutes=MINUTES, mask=7, leader=2):
        super().__init__()
        self.program = program
        wires(self)
        for n in (300, 320, 221, 839, 854, 969, 970):
            self.bits['M', n] = True
        for pump, value in zip(PUMPS, minutes, strict=True):
            self.regs['R', 719+pump] = (mask >> (pump-1)) & 1
            self.regs['R', 2198+2*pump] = value & 65535
            self.regs['R', 2199+2*pump] = value >> 16
            self.bits['M', 199+pump] = self.bits['M', 609+pump] = True
        self.regs['R', 488] = self.regs['D', 931] = leader
        self.regs['R', 2140] = self.regs['D', 939] = 1440
        self.regs['D', 930] = 800

    def totals(self):
        return tuple(self.regs['R', n] + (self.regs['R', n+1] << 16)
                     for n in range(2200, 2208, 2))

    def scan(self, clock=False, ticks=1):
        self.bits['M', 1923] = clock
        for _ in range(ticks):
            for step in self.program:
                step(self)
            assert not self.transmissions
            assert self.bits['M', 1440] == (self.regs.get(('D', 932), 0) in (20, 90))
            for i, d in enumerate((930, 933, 935, 937, 938, 934, 942, 844, 941), 2151):
                assert self.regs['R', i] == self.regs.get(('D', d), 0), (i, d)
        return self.regs['R', 2150]

    def session(self, active):
        # Inject the external mode and RUN acknowledgements at this boundary.
        for n in (740, 770, 1000):
            self.bits['M', n] = active
        for i in PUMPS:
            self.bits['Y', i] = active and i == self.regs['D', 270]

    def state(self):
        return (self.regs['R', 2150], self.regs['R', 2151], self.regs['R', 488],
                self.regs['R', 2154], self.regs['R', 2157])


def counter_writers(part, nets):
    # Include reviewed FUN150 receive ranges in the possible writes.
    bus = bus_audit(nets, part['records'], include_sources=True)
    _, writers = dependencies(nets, bus)
    for i in range(8):
        assert refs(writers[f'R{2200+i}']) == [f'60.0{2+i//2}']
    assert refs(writers['R2151']) == ['60.RT087']
    assert refs(writers['D930']) == [
        '60.RT003', '60.RT020', '60.RT025', '60.RT028', '60.RT034',
        '60.RT063', '60.RT080']
    assert refs(writers['R2140']) == ['60.RT002', '95.S054']


def startup(program):
    # Feed artificial retained words. This says nothing about actual battery
    # state, the transfer options of WinProLadder or external writers.
    for marker, interval, stored, shadow, expect_limit, expect_minutes in (
        (27106, 1440, 800, 1440, 1440, 800),
        (27106, 1440, 65535, 1440, 1440, 0),
        (27106, 1440, 800, 720, 1440, 0),
        (27106, 0, 0, 0, 0, 0),
        (0, 0, 800, 0, 1440, 0),
        (0, 720, 800, 720, 720, 0),
    ):
        m = Rotation(program)
        m.bits['M', 300] = m.bits['M', 320] = False
        m.bits['M', 1924] = m.bits['M', 1410] = m.bits['M', 1411] = True
        m.regs['D', 959], m.regs['D', 939] = marker, shadow
        m.regs['R', 2140], m.regs['D', 930] = interval, stored
        m.regs['D', 932], m.regs['D', 933], m.regs['D', 935] = 20, 3, 2
        assert m.scan() == 0 and m.regs['D', 959] == 27106
        m.bits['M', 1924] = False
        assert m.scan() == 0 and m.totals() == MINUTES
        assert not any(m.bits['M', i] for i in (1410, 1411, 1421, 1440))
        assert m.regs['R', 2140] == expect_limit
        assert [m.regs['R', i] for i in (2151, 2152, 2153, 488)] == [expect_minutes, 0, 0, 0]
    print('6 STOP startup fixtures: retained totals, invalid time, edit, first use PASS')


def programs(source, candidate):
    before, old = indexed(checked(source, PDW))
    after, new = indexed(checked(candidate, CANDIDATE))
    counter_writers(before, old)
    counter_writers(after, new)
    names = list(new)[144:376]
    assert names[0].startswith('50.01 | CASCADE_PERMIT')
    assert names[-1].startswith('60.119 | AUTO_CONTEXT_COMMIT')
    start = list(old).index(names[0])
    assert list(old)[start:start+len(names)] == names
    assert all(old[name] == new[name] for name in names)
    return tuple(rung(new[name]) for name in names), list(new)


def ranking(program):
    # Put the higher 16-bit word ahead of the lower one in some comparisons.
    samples = [*permutations((1, 65535, 65536, 131074)), (77, 77, 77, 77)]
    cases = 0
    for minutes in samples:
        for mask in range(1, 16):
            enabled = [i for i in PUMPS if mask & (1 << (i-1))]
            expected = sorted(enabled, key=lambda i: minutes[i-1])
            for lead in enabled:
                m = Rotation(program, minutes, mask, lead)
                assert m.scan(ticks=2) == 1  # D270 is captured after the timer logic.
                want = expected + [0] * (4-len(expected))
                for order in (RANK, range(480, 484)):
                    assert [m.regs['R', i] for i in order] == want, (mask, minutes)
                reserve = next((i for i in expected if i != lead), 0)
                assert m.regs['R', 2156] == reserve and m.regs['D', 270] == lead
                cases += 1
    assert cases == 800
    print(cases, 'rank / membership / leader cases, ties and high words PASS')


def counters(program):
    for mask in range(16):
        m = Rotation(program, (65535,)*4, 15)
        for pump in PUMPS:
            m.bits['Y', pump] = bool(mask & (1 << (pump-1)))
        m.scan()
        assert m.totals() == (65535,)*4
        for count in (1, 2):
            m.scan(clock=True, ticks=3)
            m.scan(ticks=2)
            assert m.totals() == tuple(65535 + count * ((mask >> i) & 1) for i in range(4))
        assert m.regs['R', 2151] == 800  # no group RUN confirmation
    print('16 output masks, rising edges, held clock and carry 65535 -> 65536 PASS')


def armed(program, mask=7):
    m = Rotation(program, mask=mask)
    assert m.scan() == 1 and m.regs['D', 270] == 2 and m.bits['M', 741]
    m.session(True)
    assert m.scan(clock=True, ticks=2) == 1
    assert m.totals() == (14130, 13788, 13462, 12)
    assert m.regs['R', 2151] == 800 and m.bits['M', 1421]
    m.scan()
    return m


def clock_checks(program):
    m = armed(program)
    for minute in range(801, 1441):
        assert m.scan(clock=True) == (1 if minute < 1440 else 10)
        assert m.regs['R', 2151] == minute
        if minute != 1440:
            m.scan()
    assert m.totals() == (14130, 14428, 13462, 12)
    assert m.state() == (10, 1440, 2, 0, 0)
    assert m.regs['R', 2156] == 3
    paused = armed(program)
    paused.session(False)
    paused.scan(clock=True)
    assert paused.regs['R', 2151] == 800 and not paused.bits['M', 1421]
    paused.session(True)
    for minute in (800, 801):
        paused.scan()
        paused.scan(clock=True)
        assert paused.regs['R', 2151] == minute
    for interval, display in ((0, 0), (65535, 91), (360, 1)):
        changed = deepcopy(m)
        changed.regs['R', 2140] = interval
        assert changed.scan() == display
        assert changed.state() == (display, 0, 2, 4, 0)
        assert not changed.bits['M', 1421]
    print('Timed rotation 800 -> 1440, pause, rearm and interval edit PASS')
    return m


def at_stop(program, mask):
    m = armed(program, mask)
    m.regs['D', 930] = 1439
    m.scan(clock=True)
    assert m.scan(ticks=30) == 20
    m.session(False)
    # M744 is the saved preceding-scan test of all four Y outputs.
    assert m.scan() == 20 and m.bits['M', 744]
    return m


def handover(program, pending):
    waiting = armed(program, mask=2)
    waiting.regs['D', 930] = 1439
    assert waiting.scan(clock=True) == 11 and waiting.scan(ticks=35) == 11
    assert waiting.state() == (11, 1440, 2, 0, 0) and not waiting.bits['M', 1440]
    assert pending.scan(ticks=29) == 10 and pending.timers['T', 81] == 29
    lost = deepcopy(pending)
    lost.bits['M', 612] = False
    lost.session(False)
    assert lost.scan() == 1 and lost.state() == (1, 1440, 2, 4, 0)
    assert lost.timers['T', 81] == 0
    assert pending.scan() == 20 and pending.regs['R', 2152] == 3
    assert not pending.bits['M', 450] and not pending.bits['M', 741]
    assert pending.scan(ticks=2) == 20 and pending.regs['R', 488] == 2
    pending.session(False)
    assert pending.scan() == 20
    for inhibit in (1034, 1013, 1027, 1021, 1000, 744, 761):
        blocked = deepcopy(pending)
        blocked.bits['M', 1034] = True
        blocked.bits['M', inhibit] = inhibit not in (1034, 744)
        assert blocked.scan() == 20 and blocked.regs['R', 488] == 2, inhibit
    pending.bits['M', 1034] = True
    assert pending.scan() == 30 and pending.regs['D', 270] == 3
    assert pending.regs['R', 2157] == 0
    for stage in (pending, at_stop(program, 7)):
        cancelled = deepcopy(stage)
        cancelled.bits['M', 300] = cancelled.bits['M', 320] = False
        assert cancelled.scan() == 0 and cancelled.regs['R', 488] == 0
        assert not cancelled.bits['M', 741] and not cancelled.bits['M', 450]
    for fault in (771, 849, 968, 1270):
        error = deepcopy(pending)
        error.bits['M', fault] = True
        assert error.scan() == 90 and error.regs['R', 2154] == 6
        assert not error.bits['M', 450] and not error.bits['M', 741]
    late = deepcopy(pending)
    assert late.scan(ticks=1199) == 30
    assert late.scan() == 90 and late.regs['R', 2154] == 9
    assert late.regs['R', 2157] == 0 and not late.bits['M', 450]
    pending.session(True)
    assert pending.scan() == 1 and pending.state() == (1, 0, 3, 1, 1)
    assert pending.regs['R', 2159] == 3
    print('Reserve delay 29/30, no reserve, stop gates, cancel, 4 faults, timeout 1199/1200 PASS')


def lost_target(program):
    for mask, target in ((7, 1), (6, 2)):
        for excluded_by in (612, 202, 642):  # link, readiness, leader inhibition of #3
            m = at_stop(program, mask)
            m.bits['M', 1034] = True
            m.bits['M', excluded_by] = excluded_by == 642
            assert m.scan() == 20 and m.regs['R', 2152] == target
            assert m.regs['R', 488] == 2 and not m.bits['M', 1443]
            assert m.scan() == 30 and m.regs['D', 270] == target
            m.session(True)
            changed = int(target != 2)
            assert m.scan() == 1 and m.state() == (1, 0, target, 2-changed, changed)
    m = at_stop(program, 6)
    m.bits['M', 1034] = True
    m.bits['M', 611] = m.bits['M', 612] = False
    assert m.scan(ticks=32) == 20 and m.regs['R', 488] == 0
    assert not m.bits['M', 450] and not m.bits['M', 741]
    print('Lost #3 at stop: alternate #1, old #2 without switch credit, or no target PASS')


def repeated_loss(initial, scan, lost, first, expected):
    """Two errors with a single good reply between them, then two good sweeps."""
    cpu = deepcopy(initial)
    pressure = lost + 4
    for slot in (lost, pressure):
        assert cpu.active()[slot][0] == lost + 1
    assert cpu.active()[lost][2] == 7 and cpu.active()[pressure][2] == 1

    # Inject completions at the FUN150 boundary. A pressure reply alone
    # restores the link without refreshing frequency and current.
    events = ((lost, True), (first, False), (pressure, True),
              (pressure, False), (lost, False))
    for tick, (slot, failed) in enumerate(events, 10):
        quality = cpu.tick(tick, slot, failed=failed)
        offline = 1 << lost if failed else 0
        assert cpu.mask(610) == (15 ^ offline)
        if tick == 11:
            assert bool(quality[lost]) == (first == lost)
        # Check the first pass as well as the next one. The alarm coils
        # are evaluated by scan(), not by the synthetic bus completion.
        for _ in range(2):
            assert scan(cpu) == expected, (lost, first, tick, expected)
            assert cpu.mask(1559) == offline
            assert cpu.mask(1200) == expected and cpu.mask(360) == 0

    for _ in range(2):
        for slot in range(len(cpu.active())):
            tick += 1
            cpu.tick(tick, slot)
            assert scan(cpu) == expected
            assert cpu.mask(1200) == expected and cpu.mask(360) == 0
            assert cpu.mask(610) == 15 and cpu.mask(1559) == 0


def group_loss(raw, names):
    """Join queue capture to the saved RUN gates, with only the leader demanded."""
    nets = indexed(raw)[1]
    order = sorted(set(range(144, 376)).union(GATES))
    assert len(order) == 324
    selected = [names[i] for i in order]
    wanted = set(selected)
    assert [name for name in nets if name in wanted] == selected
    mixed = tuple(rung(nets[name]) for name in selected)
    base = Bench(raw)
    base.gates = tuple(nets[names[i]] for i in GATES)
    for i in range(8):
        base.tick(i, i, received=(350+i-4,) if i >= 4 else None)

    def scan(cpu):
        for step in mixed:
            step(cpu)
        assert not cpu.transmissions
        return cpu.mask(1, 'Y')

    counts = [0, 0, 0]  # lost leader, idle member, outside membership
    repeats = 0
    for lead in range(4):
        ready = deepcopy(base)
        demand = 1 << lead
        ready.seed('auto', lead, demand)
        wires(ready)
        for n in (839, 854, 969, 970):
            ready.bits['M', n] = True
        for n in (450, 740, 741, 1000):
            ready.bits['M', n] = False
        ready.bits['Y', lead+1] = False
        ready.regs['D', 931] = lead + 1
        ready.regs['R', 2140] = ready.regs['D', 939] = 1440
        for i, minutes in enumerate(MINUTES):
            ready.regs['R', 2200+2*i] = minutes
        for mask in range(1, 16):
            if not demand & mask:
                continue
            initial = deepcopy(ready)
            for i in range(4):
                initial.regs['R', 720+i] = (mask >> i) & 1
            # Capture the full membership through 60.112-119 with Y off.
            assert scan(initial) == 0 and initial.mask(750) == mask
            assert initial.bits['M', 741] and initial.regs['D', 270] == lead+1
            initial.bits['M', 1000] = True  # one pre-authorised simulated session
            assert scan(initial) == demand and scan(initial) == demand
            for lost in range(4):
                m = deepcopy(initial)
                m.tick(10, lost, failed=True)
                assert m.mask(610) == (15 ^ (1 << lost))
                member = bool(mask & (1 << lost))
                expected = 0 if member else demand
                assert scan(m) == expected, (mask, lead, lost)
                assert m.bits['M', 741] == m.bits['M', 740] == (not member)
                assert m.mask(1200) == expected
                assert scan(m) == expected
                m.tick(11, lost)
                assert m.mask(610) == 15
                assert scan(m) == expected and scan(m) == expected
                counts[0 if lost == lead else 1 if member else 2] += 1
                for first in (lost, lost + 4):
                    repeated_loss(initial, scan, lost, first, expected)
                    repeats += 1

            if mask == 7 and lead == 1:
                # Also check a scheduled handover while Y2 alone was on.
                initial.regs['D', 930] = 1439
                initial.bits['M', 1421] = initial.bits['M', 1923] = True
                assert scan(initial) == demand and initial.regs['R', 2150] == 10
                initial.bits['M', 1923] = False
                for _ in range(29):
                    assert scan(initial) == demand
                assert scan(initial) == 0 and initial.regs['R', 2150] == 20
                assert initial.regs['R', 488] == 2 and initial.regs['R', 2152] == 3
                assert not initial.bits['M', 740] and not initial.bits['M', 1000]
    assert counts == [32, 48, 48]
    assert repeats == 256
    print(len(order), 'rungs: loss of leader / idle member / nonmember', counts,
          'and scheduled Y2 drop PASS,', repeats, 'double losses and recoveries PASS')


def exercise(source, candidate):
    if not __debug__:
        raise RuntimeError('Assertions are required for offline verification')
    program, names = programs(source, candidate)
    print(len(program), 'consecutive rungs identical in r1m and r1q')
    startup(program)
    ranking(program)
    counters(program)
    pending = clock_checks(program)
    handover(program, pending)
    lost_target(program)
    for name, path, expected in (('r1m', source, PDW), ('r1q', candidate, CANDIDATE)):
        print(name, end=' ')
        group_loss(checked(path, expected), names)


if __name__ == '__main__':
    exercise(*map(Path, sys.argv[1:]))

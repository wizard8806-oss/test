"""Offline only. Verify the origin of the VFD 2 pressure and the shared PI buffer.

Run with a private copy of the reviewed r1q PDW. No transport, no live PLC scan,
no profile changes. Only selected in-memory instructions and synthetic inputs.
"""
from argparse import ArgumentParser
from itertools import product
from pathlib import Path
import sys

if sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from audit_oshsky_r1m import checked, dependencies, indexed, short
from prepare_setpoint_feedback_01 import networks
from audit_oshsky_remote_writers import bus_audit, master_tables
from prepare_oshsky_r1q import CANDIDATE
from test_oshsky_r1q import PollCPU
from validate_oshsky_stop4_capture import CPU, TableCPU


def check_rotation(data):
    """Inject only synthetic completions. One auxiliary reply fails on pass 6."""
    cpu = PollCPU(data)
    feedback = (2, 1, 1, 13, 205, 4, 0x1012 + 1)
    sensor = (2, 1, 1, 13, 216, 4, 0x100E + 1)
    counts = {205: 0, 216: 0}
    for step in range(1, 51):
        for slot in range(10):
            captured = cpu.active()
            row = captured[slot]
            assert len(captured) == 10
            assert (row == sensor) == (slot == 5)
            assert (row == feedback) == (slot == 9 and step % 5 == 1)
            received = None
            failed = row == feedback and step == 6
            if row in (sensor, feedback):
                counts[row[4]] += 1
                if not failed:
                    received = [step + (300 if row == sensor else 1000)]
            quality = cpu.tick(10 * step + slot, slot, failed, captured, received)
        assert cpu.regs['D', 216] == 300 + step
        assert cpu.regs['R', 2840] == step  # synthetic PLC clock
        if step == 6:
            assert not cpu.bits['M', 611]
        if step == 7:
            # Main block and link recovered, but auxiliary word is still old.
            assert quality[1] == 1 and cpu.bits['M', 611]
        if step <= 10:
            assert cpu.regs['D', 205] == 1001
        elif step == 11:
            assert cpu.regs['D', 205] == 1011
    assert counts == {205: 10, 216: 50} and not cpu.transmissions
    return counts


def check_channel_pair(data):
    """Check both pressure paths with different values and both table timings."""
    words = {212: (1, 0x100E), 216: (2, 0x100E),
             202: (1, 0x1012), 215: (1, 0x1012), 205: (2, 0x1012)}
    for latch in (False, True):
        cpu = PollCPU(data)
        seen = {word: [] for word in words}
        for step in range(1, 51):
            saved = cpu.active()
            for slot in range(10):
                rows = saved if latch else cpu.active()
                dest = rows[slot][4]
                response = None
                if dest in words:
                    drive, register = words[dest]
                    assert rows[slot] == (drive, 1, 1, 13, dest, 4, register + 1)
                    seen[dest].append(step)
                    response = [drive * 1000 + step]
                cpu.tick(step * 10 + slot, slot, False, rows, response)
            for word, steps in seen.items():
                if steps:
                    assert cpu.regs['D', word] == words[word][0] * 1000 + steps[-1]
        assert all(seen[n] == list(range(1, 51)) for n in (212, 216))
        for n in (202, 205, 215):
            assert len(seen[n]) == 10
            assert all(b - a == 5 for a, b in zip(seen[n], seen[n][1:]))
        assert set(seen[205]).isdisjoint(seen[215])
        assert not cpu.transmissions


def check_auxiliary_error(data):
    """Would a read-only diagnostic share the normal VFD 2 fault indication?

    Model a hypothetical reply at the duplicate VFD 1 slot. Change only a
    detached list of synthetic completion metadata. No PDW or descriptor
    is exported. The model does not determine actual F5-17 support.
    """
    duplicate = (1, 1, 1, 13, 215, 4, 0x1012 + 1)
    cases = 0
    for latch, fail in product((False, True), repeat=2):
        cpu = PollCPU(data)
        for step in range(1, 51):
            saved = cpu.active()
            for slot in range(10):
                rows = list(saved if latch else cpu.active())
                test = rows[slot] == duplicate
                if test:
                    assert cpu.bits['M', 611]
                    rows[slot] = (2, 1, 1, 13, 215, 4, 0xF511 + 1)
                value = [78] if test and not fail else None  # synthetic
                quality = cpu.tick(step * 10 + slot, slot, test and fail, rows, value)
                if test:
                    assert cpu.bits['M', 611] == (not fail)
                    assert quality[1] == 1  # main frequency can still look valid
                    cases += 1
        assert not cpu.transmissions
    assert cases == 40


class BufferCPU(TableCPU):
    def reg(self, operand):
        # ROM table for the saved setpoint preflight.
        if 0x3160 <= operand <= 0x3180 and operand % 2 == 0:
            return 'R', 6200 + (operand - 0x3160) // 2
        return super().reg(operand)


def check_buffer(code, table):
    """An accepted target can change before its ten-word reply arrives."""
    assert table[1] == [1, 1, 10, 13, 610, 4, 0xF500 + 1]
    cases = 0
    for old, new in product(range(1, 5), repeat=2):
        cpu = BufferCPU()
        values = [0xA550, 0x0702, *table[0], *table[1], 0]
        for i, value in enumerate(values):
            cpu.regs['R', 6200 + i] = value
        cpu.bits['M', 908] = True  # input at the start of this isolated slice
        prior = [old * 100 + offset for offset in range(10)]
        for i, value in enumerate(prior):
            cpu.regs['D', 610 + i] = value
        cpu.regs['D', 666] = new
        for rung in ('19', '27', '28', '29', '30', '32', '32A', '36', '38A', '38B'):
            cpu.execute(code['65.K' + rung])
        assert cpu.regs['D', 652] == new
        assert [cpu.regs['D', i] for i in range(802, 809)] == [new, *table[1][1:]]
        assert all(cpu.regs['D', i] == 0x8000 for i in (610, 612, 618, 619))
        assert [cpu.regs['D', i] for i in range(614, 618)] == prior[4:8]
        cases += old != new
    return cases


def check_selection(code):
    # Use already scaled input values. The raw feedback is a third distinct word.
    for available, broken in product((0, 1), repeat=2):
        cpu = CPU()
        cpu.set(M741=True, D270=2, M610=available, M640=broken, M611=True,
                M641=False, R120=216, R122=240, D205=1731)
        for key in ('65.13', '65.14', '65.15', '65.16', '65.17',
                    '10.01', '95.087', '95.090', '95.091', '95.103'):
            cpu.execute(code[key])
        assert cpu.value('R2304') == 2
        expected = (1, 216) if available and not broken else (2, 240)
        assert (cpu.value('R2308'), cpu.value('R2302')) == expected
        assert cpu.value('D205') == 1731


def check_role(code, writers):
    # Only the cached mode enters the setpoint verification. The last mirror
    # exports WM968, where bit 1 is M969. Compare its saved native instruction.
    assert {short(k) for k in writers['M969']} == {'65.J39'}
    assert {short(k) for k in writers['R2856']} == {'95.SP007'}
    mirror = networks()[-1]
    assert (mirror['source'], mirror['destination']) == ('WM968', 'R2856')
    assert code['95.SP007'].hex() == mirror['expectedCodeHex']
    count = 0
    for confirmed, mode, match in product((False, True), range(10), (False, True)):
        cpu = CPU()
        # No changes to the saved file. Hold the other permits true and vary
        # the cached F0-01 and the equality between verified and selected target.
        cpu.set(M711=confirmed, D261=mode, R2325=999, M751=1, M611=1,
                D270=2, R488=2, M870=1, M871=1, M872=1, M873=1, M771=0,
                M450=1, M743=1, M984=1, M990=1, M991=1, M999=1, M1034=1,
                M968=0, M964=1, M981=1, D672=2, D673=300 if match else 290, R2100=300)
        for key in ('65.G04', '65.G09', '65.J09D', '65.J10', '65.J38',
                    '65.J39', '95.136', '95.137'):
            cpu.execute(code[key])
        assert cpu.value('R2325') == (mode if confirmed else 0)
        assert cpu.value('M969') == (confirmed and mode == 6 and match)
        count += 1
    return count


def check(source):
    if not __debug__:
        raise RuntimeError('Run this verification without -O')
    data = checked(source, CANDIDATE)
    part, programs = indexed(data)
    records = part['records']
    code = {short(k): v for k, v in programs.items()}
    bus = bus_audit(programs, records, include_sources=True)
    readers, writers = dependencies(programs, bus)
    assert not readers.get('D205')
    for word in ('D202', 'D205', 'D212', 'D215', 'D216'):
        assert {short(key) for key in writers[word]} == {'65.00'}
    for number in range(614, 618):
        assert {short(key) for key in writers[f'D{number}']} == {'65.K47C'}
    counts = check_rotation(data)
    check_channel_pair(data)
    check_auxiliary_error(data)
    check_selection(code)
    roles = check_role(code, writers)
    mixed = check_buffer(code, master_tables(records)['R6200'])
    assert source.read_bytes() == data
    print(f'50 passes. Scheduled D205: {counts[205]}, D216: {counts[216]}.')
    print('Both pressure channels, two table timings and 40 simulated diagnostic completions checked.')
    print(f'4 source and {roles} cached role/setpoint cases.',
          f'Prior PI words survive all {mixed} target changes before reply.')


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='Saved r1q PDW, read only')
    check(parser.parse_args().source)

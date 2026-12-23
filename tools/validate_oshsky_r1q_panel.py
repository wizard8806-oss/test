"""Replay the two saved PLC schedules through the unchanged r1l C macro.

Inputs are the exact r1m, generated r1q and original r1l files, in that order.
The panel clock and register batches are simulated. No physical I/O.
"""
from itertools import groupby, islice
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from audit_oshsky_r1m import PDW, SKM, checked
from build_cascade_r10 import r
from build_native_merge_r16 import macro_mirrors
from prepare_oshsky_r1q import CANDIDATE
from test_oshsky_r1q import PollCPU, scans


HEADER = """
#include <assert.h>
#include <stdio.h>
typedef int IN;
static unsigned short LocalWord[65536],LocalBit[65536],Aw[5],Te[14],Co[1],Fa[18],
    OshRemoteStatus[10],OshResetStatus[20],CascadeBlock[6],CascadeMode[1],Ack;
#define AlarmWords Aw
#define MapVersion 32
#define OshTelemetry Te
#define OshContract Co
#define OshFault Fa
#define BootAck Ack
#define MarcoInit
"""

DRIVER = r"""
int main(void) {
    unsigned t;
    LocalBit[60107]=1; Aw[4]=32; Co[0]=27110;
    while (scanf("%u",&t)==1) {
        for (unsigned j=0;j<14;++j) assert(scanf("%hu",&Te[j])==1);
        for (unsigned j=0;j<18;++j) assert(scanf("%hu",&Fa[j])==1);
        unsigned sec=t/10%60;
        LocalWord[60000]=sec/10*16+sec%10;
        Macro_main(NULL);
        unsigned mask=0;
        for (unsigned i=0;i<4;++i) if (LocalBit[2100+i]) {
            assert(LocalWord[54152+i]==Te[i] && LocalWord[54000+i]==Te[4+i]);
            mask|=1<<i;
        }
        printf("%u %u %u %u %u\n",t,mask,LocalWord[54420],LocalWord[54154],LocalWord[54002]);
    }
}
"""


REGISTERS = [r(n) for n in (*range(2500, 2514), *range(3610, 3628))]


def snapshot(raw, reject=None):
    # Five seconds of initial acquisition, then one model minute.
    return [[cpu.get(reg) for reg in REGISTERS]
            for _, cpu, _ in islice(scans(raw, passes=18, reject=reject), 650)]


def displayed(program, rows, step=1, lag=0, freeze=False, warmup=50, phase=0):
    inputs, expected = [], []
    assert len(rows) == warmup + 600
    assert 0 <= phase < step
    for t in range(len(rows)):
        updated = max(0, t - (t - phase) % step)
        if freeze:
            updated = min(updated, 200)
        values = rows[updated][:14] + rows[max(0, updated-lag)][14:]
        inputs.append(" ".join(map(str, [t] + values)))
        expected.append((values[2], values[6]))
    output = subprocess.check_output([program], text=True, input="\n".join(inputs) + "\n")
    events = [list(map(int, line.split())) for line in output.splitlines()]
    assert len(events) == len(rows)
    for tick, (t, mask, state, freq, amps) in enumerate(events):
        assert tick == t
        if mask & 4:
            assert (freq, amps) == expected[t]
    return events[warmup:]


def panel(program, rows, step=1, lag=0, freeze=False, warmup=50):
    stable = displayed(program, rows, step, lag, freeze, warmup)
    gaps = [len(list(items)) for lost, items in groupby(stable, lambda x: not (x[1] & 4)) if lost]
    hidden = [sum(not (event[1] & (1 << i)) for event in stable) for i in range(4)]
    return gaps, hidden, [e[2] for e in stable]


def check_video_pattern(exe, old, new):
    # Which frequency/current pairs were visible on 22 Dec? 2-4, then 1, then all.
    # Sweep hypothetical panel sampling, keeping the same PLC traces throughout.
    matched = exact = cases = 0
    for step in range(1, 21):
        for phase in range(step):
            events = displayed(exe, old, step, phase=phase)
            runs = [(mask, len(list(group))) for mask, group in groupby(events, lambda e: e[1])]
            durations = [b[1] for a, b, c in zip(runs, runs[1:], runs[2:])
                         if (a[0], b[0], c[0]) == (0b1110, 0b0001, 0b1111)]
            matched += bool(durations)
            exact += 16 in durations
            cases += 1
            assert all(e[1] == 15 for e in displayed(exe, new, step, phase=phase))
    assert (cases, matched, exact) == (210, 69, 15)
    print("Panel sampling cases", cases, "r1m visibility pattern", matched,
          "including 1.6 s", exact, "r1q all four visible")


def one_drive(raw, reply, timeout):
    """Only drive 1 responds. Use the active table, including the rotating pair."""
    cpu = PollCPU(raw)
    rows, updates = [], []
    slot = remaining = 0
    for t in range(680):
        if not remaining:
            table = cpu.active()
            assert len(table) == 10
            absent = table[slot][0] != 1
            remaining = timeout if absent else reply
        remaining -= 1
        previous = cpu.get(r(3624))
        cpu.tick(t, slot if not remaining else None, absent and not remaining)
        if cpu.get(r(3624)) != previous:
            updates.append(t)
        if not remaining:
            slot = (slot + 1) % 10
        rows.append([cpu.get(reg) for reg in REGISTERS])
    assert not cpu.transmissions
    return rows, sorted({b-a for a, b in zip(updates, updates[1:])})


def check_one_drive(exe, source, candidate):
    # Tenths of a second. The two programs should have identical short cycles.
    for reply, timeout, intervals, lost in (
        (4, 4, [40], 0), (6, 6, [60], 100), (2, 5, [38, 41, 44], 0),
        (2, 6, [44, 48, 52], 10), (2, 7, [50, 55, 60], 60),
    ):
        rows, periods = one_drive(source, reply, timeout)
        assert periods == intervals
        new, new_periods = one_drive(candidate, reply, timeout)
        assert (rows, periods) == (new, new_periods)
        assert {(row[0], row[4], row[10]) for row in rows[80:] if row[10]} == {(0, 0, 1)}
        _, hidden, _ = panel(exe, rows, warmup=80)
        assert hidden == [lost, 600, 600, 600]
        print("100 ms ticks, drive 1 only, reply", reply, "timeout", timeout,
              "intervals", periods, "hidden", hidden[0])


def check(base, candidate, skm):
    source = checked(base, PDW)
    old = snapshot(source)
    raw = checked(candidate, CANDIDATE)
    new = snapshot(raw)
    assert {(row[2], row[6], row[12]) for row in new[50:]} == {(293, 143, 2)}
    first, second = macro_mirrors(checked(skm, SKM))
    assert first == second
    macro = first[4:].decode("utf-16-be").replace("\r", "")
    with TemporaryDirectory(dir=Path.cwd()) as folder:
        path = Path(folder)
        (path / "MacroInit.h").write_text(HEADER, encoding="utf-8")
        (path / "panel.c").write_text(macro + DRIVER, encoding="utf-8")
        exe = path / "panel"
        subprocess.run(["gcc", "-std=c11", "-O1", "panel.c", "-o", exe], cwd=path, check=True)
        for step, lag in ((1, 0), (5, 2), (10, 5)):
            gaps, hidden, _ = panel(exe, old, step, lag)
            assert all(hidden)
            if step == 1:
                assert gaps == [16] * 6
            fixed, hidden, status = panel(exe, new, step, lag)
            assert not fixed and not any(hidden) and set(status) == {1}
            print("100 ms ticks, update", step, "lag", lag, "drive 3 gaps", gaps, "->", fixed)
        loss = snapshot(raw, reject=lambda t, slot: 180 <= t < 340 and slot == 2)
        gaps, hidden, status = panel(exe, loss)
        assert len(gaps) == 1 and hidden == [0, 0, gaps[0], 0] and status[-1] == 1
        # Standstill with valid zeros, followed by movement. The values must
        # change without a hidden interval. Only the panel inputs are varied.
        transition = [row.copy() for row in new]
        for row in transition[100:300]:
            row[2], row[6], row[12] = 0, 0, 1
        assert panel(exe, transition)[1] == [0] * 4
        # A frozen heartbeat at 20 s must still clear all four displays at 23 s.
        assert panel(exe, new, freeze=True)[1] == [420] * 4
        print("PASS valid zeros, individual loss, recovery and common heartbeat expiry")
        check_one_drive(exe, source, raw)
        check_video_pattern(exe, old, new)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Expected r1m.pdw r1q.pdw r1l.skm")
    check(*map(Path, sys.argv[1:]))

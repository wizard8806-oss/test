"""Replay the saved Oshsky link, alarm and RUN gates in memory.

python -B tools/test_oshsky_r1q_protection.py r1m.pdw r1q.pdw

FUN150 results, scaled pressures and external permissives are inputs.
No I/O, full CPU task, automatic re-election, motor or new start sequence.
"""
from copy import deepcopy
from pathlib import Path
import sys

from audit_oshsky_r1m import PDW, checked, indexed
from oshsky_drive_sim import OUTAGES
from prepare_oshsky_r1q import CANDIDATE
from test_oshsky_drive_sim import cycle_delays, read as read_block
from test_oshsky_r1q import PollCPU
from validate_three_pump_pdw_candidate import Machine as Logic

DRIVES = range(4)
ALL = 15
PRESSURES = (300, 302, 304, 306)
# Indices in the SHA-checked r1q only. Look up r1m by the full indexed name.
# Hold a selected group, existing session and valid external permits. Include
# the selector, physical readiness, pressure choice, alarms and final Y coils.
GATES = (
    52, 53, 57, 59, *range(79, 86),  # inputs and selector
    *range(150, 157), 448,  # available drives and manual context
    *(450 + 7*i + j for i in DRIVES for j in (0, 1)),
    *range(1003, 1009), *range(1021, 1025),  # source and broken sensors
    *range(1160, 1167, 2),  # retained VFD fault inhibitions
    *range(1254, 1258), *range(1263, 1287), 1319, *range(1460, 1464),
    # Manual permits and drop rungs. Drive 4 has an intervening recorder.
    1643, 1644, 1647, 1649, 1650, 1653, 1655, 1656, 1659, 1661, 1662, 1666,
    1722, *(1830 + 3*i + j for i in DRIVES for j in (0, 1)),
    *range(2144, 2148),
)


class Bench(PollCPU):
    def mask(self, start, bank="M"):
        return sum(1 << i for i in DRIVES if self.bits.get((bank, start+i)))

    def settle(self):
        # Propagate changes through earlier rungs on the next passes.
        # No further time ticks or bus completions during these passes.
        for _ in range(3):
            for code in self.gates:
                Logic.execute(self, code)
        assert not self.transmissions
        return self.mask(1, "Y")

    def seed(self, mode, leader, group):
        self.bits["X", 8] = mode == "auto"
        self.bits["X", 9] = mode == "manual"
        for n in range(1, 8):
            self.bits["X", n] = True
        for n in (330, 331, 400, 450, 741, 743, 745, 770, 843, 1012):
            self.bits["M", n] = True
        for n in (2329, 2498, 2499):
            self.regs["R", n] = 27110
        self.regs["D", 270] = self.regs["D", 840] = self.regs["R", 488] = leader + 1
        for i in DRIVES:
            member = bool(group & (1 << i))
            self.regs["R", 120+2*i] = PRESSURES[i]
            for n in (404, 710):
                self.bits["M", n+i] = True
            for n in (750, 470):
                self.bits["M", n+i] = member
            for n in (360, 1620):
                self.bits["M", n+i] = member and mode != "auto"
            self.regs["D", 260+i] = 6 if mode == "auto" and i == leader else 8
        # Fill readiness and pressure rungs before injecting an active session.
        self.settle()
        self.bits["M", 1000] = mode != "manual"
        assert self.settle() == (0 if mode == "stop" else group)
        self.check_link(ALL)

    def check_link(self, live, inputs=ALL):
        assert self.mask(610) == live
        assert self.mask(1559) == ALL ^ live
        available = live & inputs
        assert self.mask(408) == self.mask(1400) == available
        assert self.bits["M", 412] == (not available)  # AUTO_NO_PUMPS
        assert self.bits["M", 620] == self.bits["M", 102] == bool(live)
        source = (live & -live).bit_length()
        assert self.regs["R", 130] == source
        assert self.regs["R", 101] == (PRESSURES[source-1] if source else 0)


def transitions(base):
    count = 0
    for mode in ("stop", "manual", "auto"):
        for lead in DRIVES:
            for group in range(1, ALL+1):
                if not (group & (1 << lead)) or (mode != "auto" and group != 1 << lead):
                    continue
                ready = deepcopy(base)
                ready.seed(mode, lead, group)
                for loss in range(1, ALL+1):
                    b = deepcopy(ready)
                    for i in DRIVES:
                        if loss & (1 << i):
                            b.tick(10+i, i, failed=True)
                    expected = group if mode != "stop" and not (group & loss) else 0
                    for i in DRIVES:
                        assert bool(b.regs["R", 2510+i]) == (not loss & (1 << i))
                    assert b.settle() == expected, (mode, lead, group, loss)
                    b.check_link(ALL ^ loss)
                    assert b.mask(710) == ALL ^ loss
                    assert b.mask(1200) == (expected if mode == "auto" else 0)
                    assert b.mask(360) == (expected if mode == "manual" else 0)
                    for i in DRIVES:
                        if loss & (1 << i):
                            q = b.tick(15+i, i)
                            assert q[i] and b.settle() == expected
                    b.check_link(ALL)
                    # Returning replies alone cannot reconfirm a lost mode.
                    assert b.mask(710) == ALL ^ loss
                    count += 1
    return count


def boundaries(base):
    for i in DRIVES:
        target = 1 << i
        for mode in ("manual", "auto"):
            ready = deepcopy(base)
            ready.seed(mode, i, target)
            b = deepcopy(ready)
            b.tick(10, i)
            for t in range(11, 60):
                b.tick(t)
            assert b.settle() == target and b.bits["M", 610+i]
            assert b.tick(60)[i] == 0 and b.settle() == 0
            b.check_link(0)
            assert b.tick(61, i)[i] and b.settle() == 0
            b.check_link(target)

            # A valid pressure response keeps the link alive even if the
            # seven-word sample ages out. No failed completion in this case.
            b = deepcopy(ready)
            b.tick(10, i)
            for t in range(11, 61):
                q = b.tick(t, (t-11) % 4 + 4 if t % 3 == 0 else None)
            assert not q[i] and not b.regs["R", 3616+i]
            assert b.settle() == target
            b.check_link(ALL)
            assert b.tick(61, i)[i] and b.settle() == target

            # Conversely a pressure request error can take the link down
            # while the last sample still has valid frequency and current.
            b = deepcopy(ready)
            assert b.tick(10, 4+i, failed=True)[i] and b.settle() == 0
            b.check_link(ALL ^ target)
            assert b.tick(11, 4+i)[i] and b.settle() == 0
            b.check_link(ALL)

            b = deepcopy(ready)
            b.bits["X", i+1] = False
            assert b.settle() == 0 and b.mask(408) == ALL ^ target
            assert b.mask(610) == ALL and not b.mask(1559)

            b = deepcopy(ready)
            b.bits["X", 8] = b.bits["X", 9] = False
            assert b.settle() == 0 and not b.mask(360) and not b.mask(1200)
            b.check_link(ALL)

            b = deepcopy(ready)
            b.tick(10, i, received=(1, 9, 500, 293, 0, 0, 143))
            assert b.settle() == 0 and b.mask(1819) == target
            b.tick(11)
            b.tick(12, i, received=(3, 0, 500, 0, 0, 0, 0))
            assert b.settle() == 0 and b.mask(1819) == target


def sweeps(base):
    """Constant synthetic reply periods with the actual rotating r1q rows."""
    # Four snapshots and four pressures, then the active auxiliary pair.
    normal = cycle_delays(27)
    for period in (27, 37, 49, 50, 51, 60):
        delays = cycle_delays(period)
        for target in DRIVES:
            b = deepcopy(base)
            b.seed("auto", target, 1 << target)
            t, missing = 8, 0
            for sweep in range(6):
                for slot, length in enumerate(delays):
                    for step in range(1, length+1):
                        q = b.tick(t, slot if step == length else None)
                        assert b.mask(610) == ALL
                        if sweep >= 1:
                            missing += not q[target]
                            if not q[target]:
                                assert b.settle() == 1 << target and not b.mask(1559)
                        t += 1
                assert len(b.active()) == 10
            assert missing == 5 * max(0, period - 50), (target, period, missing)
        print("Cycle ticks", period, "stale ticks per drive in five cycles", missing)

    # Response error for one drive at a time and for all. Resume polling
    # without requesting a new AUTO sequence. Check the stable parts, leaving
    # room for a full cycle on each change of the simulated response policy.
    for loss in (1, 2, 4, 8, ALL):
        b = deepcopy(base)
        b.seed("auto", 2, 4)
        t = 8
        for sweep in range(12):
            for slot, length in enumerate(normal):
                unit = b.active()[slot][0]
                fail = 4 <= sweep < 8 and bool(loss & (1 << (unit-1)))
                for step in range(1, length+1):
                    done = step == length
                    q = b.tick(t, slot if done else None, failed=done and fail)
                    t += 1
                y = b.settle()
                if sweep in (4, 8):
                    continue
                live = ALL ^ loss if 4 < sweep < 8 else ALL
                b.check_link(live)
                assert sum(bool(v) << i for i, v in enumerate(q)) == live
                assert y == (0 if sweep > 4 and loss & 4 else 4)
            assert len(b.active()) == 10
    print("Timed failure and recovery, leader 3, four individual outages and total loss PASS")


def stop_trial(base):
    """Run all five outages in a single STOP session. No serial I/O."""
    # Check the last four seconds of each loss and the same window after
    # replies resume. Leave room for an in-flight row and a complete sweep.
    expected = {}
    for start, end, unit in OUTAGES:
        lost = (1 << (unit-1)) if unit else ALL
        for offset in range(80, 120):
            expected[start*10 + offset] = ALL ^ lost
            expected[end*10 + offset] = ALL

    for period in (27, 37, 49):
        delays = cycle_delays(period)
        for inputs in (0, ALL):
            b = deepcopy(base)
            b.seed("stop", 0, 1)
            for i in DRIVES:
                b.bits["X", i+1] = bool(inputs & (1 << i))
            slot = remaining = 0
            for t in range(1500):
                if not remaining:
                    rows = b.active()
                    assert len(rows) == 10
                    row = rows[slot]
                    muted = any(a*10 <= t < z*10 and target in (0, row[0])
                                for a, z, target in OUTAGES)
                    remaining = delays[slot]
                remaining -= 1
                if remaining:
                    quality = b.tick(t+8)
                else:
                    # A timeout is a failed completion, never a zero sample.
                    words = None if muted else read_block(row[0], row[6]-1, row[2])
                    quality = b.tick(t+8, slot, failed=muted, captured=rows, received=words)
                    slot = (slot + 1) % len(rows)
                assert b.settle() == b.mask(360) == b.mask(1200) == 0
                if t in expected:
                    b.check_link(expected[t], inputs)
                    assert sum(bool(q) << i for i, q in enumerate(quality)) == expected[t]
    print("STOP 150 s, five losses and recoveries, three periods, contacts open/closed PASS")


def exercise(source, candidate):
    old, new = checked(source, PDW), checked(candidate, CANDIDATE)
    reference = indexed(new)[1]
    names = list(reference)
    for version, raw in (("r1m", old), ("r1q", new)):
        nets = indexed(raw)[1]
        b = Bench(raw)
        b.gates = tuple(nets[names[n]] for n in GATES)
        assert len(b.gates) == len(set(GATES)) == 99
        assert b.gates == tuple(reference[names[n]] for n in GATES)
        for i in range(8):
            b.tick(i, i, received=(350+i-4,) if i >= 4 else None)
        if version == "r1q":
            sweeps(b)
            stop_trial(b)
        count = transitions(b)
        assert count == 600
        boundaries(b)
        print(version, len(GATES), "saved gates,", count, "group/loss transitions,",
              "8 x (watchdog, stale sample, pressure error, ready loss, STOP, latched fault) PASS")
        print("Stale sample alone with valid ancillary responses: link and RUN can stay set.")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 3:
        raise SystemExit(__doc__)
    exercise(*map(Path, sys.argv[1:]))

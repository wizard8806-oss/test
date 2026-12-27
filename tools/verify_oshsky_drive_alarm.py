"""Offline check of readiness, communication and the SCADA alarm word.

Usage: python -B tools/verify_oshsky_drive_alarm.py r1m.pdw r1q.pdw
FC03 completions, elapsed ticks and contact values are test inputs. No bus I/O.
Only the selected alarm networks and the existing PollCPU model run in memory.
"""

import sys
from itertools import product
from pathlib import Path

from audit_oshsky_r1m import PDW, checked, indexed
from prepare_oshsky_r1q import CANDIDATE
from test_oshsky_r1q import PollCPU
from validate_oshsky_manual_reasons import prepared, scan
from verify_oshsky_manual_panel import select


def alarm_slice(raw):
    names = [f"95.A{i:03}" for i in range(10, 18)]
    names += ["95.W003"] + [f"95.W{i:03}" for i in range(10, 18)]
    return select(indexed(raw)[1], names)


def check_contacts(networks):
    for drive, member, ready, linked in product(range(4), range(2), range(2), range(2)):
        model = prepared(
            **{
                f"R{720 + drive}": member,
                f"X{1 + drive}": ready,
                f"M{610 + drive}": linked,
            }
        )
        scan(model, networks)
        expected = ((1 - ready) << (5 + drive)) | ((1 - linked) << (9 + drive))
        assert model.value("R2550") == expected, (drive, member, ready, linked)


def check_poll(raw, networks):
    cpu = PollCPU(raw)
    cpu.select(0)
    rows = cpu.active()
    # Main seven words and a separate one-word read from the same drive.
    assert rows[3][0] == rows[7][0] == 4 and rows[6][0] != 4
    assert rows[3][2:5] == (7, 12, 2824) and rows[7][2:5] == (1, 13, 218)
    alarm = prepared(X4=1, R723=0)
    tick = 0

    def step(slot=None, failed=False):
        nonlocal tick
        tick += 1
        quality = cpu.tick(tick, slot, failed)[3]
        # Keep the other three drives healthy to isolate the fourth bit.
        alarm.set(M613=cpu.bits["M", 613])
        scan(alarm, networks)
        return alarm.value("R2550"), quality

    assert step(3) == (0, 1)
    assert step(6, failed=True) == (0, 1)
    assert step(7, failed=True) == (4096, 1)
    assert step(7) == (0, 1)
    for _ in range(49):
        assert step()[0] == 0
    assert step() == (4096, 0) and cpu.bits["T", 65]
    assert step(3) == (0, 1)
    assert step(3, failed=True) == (4096, 0)
    assert not cpu.transmissions


def verify(original, candidate):
    if not __debug__:
        raise RuntimeError("Run without -O")
    versions = checked(original, PDW), checked(candidate, CANDIDATE)
    networks = alarm_slice(versions[0])
    assert networks == alarm_slice(versions[1])
    check_contacts(networks)
    for raw in versions:
        check_poll(raw, networks)
    print("PASS: 32 contact combinations and two simulated poll sequences")


if __name__ == "__main__":
    verify(*map(Path, sys.argv[1:]))

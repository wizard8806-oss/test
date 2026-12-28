"""Offline check of readiness, communication and the SCADA alarm word.

Usage: python -B tools/verify_oshsky_drive_alarm.py r1m.pdw r1q.pdw
FC03 completions, elapsed ticks and contact values are test inputs. No bus I/O.
Only selected alarm and recorder networks and the PollCPU model run in memory.
"""

import sys
from itertools import product
from pathlib import Path

from audit_oshsky_r1m import PDW, checked, indexed
from build_oshsky_reset_abort_scope import KEY, SCOPE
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


def check_prepare_and_poll(versions):
    """An unanswered drive and a failed mode selection have different alarm bits."""
    names = ["95.A017", "95.A018", "95.W003", "95.W017", "95.W018"]
    original, candidate = (indexed(raw)[1] for raw in versions)
    assert candidate[KEY] == original[KEY] and candidate[KEY][-2 - len(SCOPE) : -2] == SCOPE
    networks = select(candidate, names)
    assert networks == select(original, names)
    for linked, failed, member in product(range(2), repeat=3):
        model = prepared(
            R723=member, X4=1, M613=linked,
            M1627=failed, R2393=100 if failed else 0,
        )
        scan(model, networks)
        assert model.value("R2550") == (1 - linked) * 4096 + failed * 8192
        # A later good reply clears only the link indication.
        model.set(M613=1)
        scan(model, networks)
        assert model.value("R2550") == failed * 8192
    # The mode indication is common to the four drives.
    for drive in range(4):
        model = prepared(**{f"M{1624 + drive}": 1, f"R{2390 + drive}": 100})
        scan(model, networks)
        assert model.value("R2550") == 8192


def check_recorder_gate(raw, networks):
    """The P4 alarm can occur without a first-event record in automatic mode."""
    codes = indexed(raw)[1]
    # Extract the saved recorder blocks at the same anchors as replay_recorders.
    blocks, pending = {}, []
    for name, body in codes.items():
        if name.startswith(("95.SD", "95.SR")):
            pending.append(body)
        elif pending:
            blocks[name], pending = pending, []
    boot = blocks["96.AR001"]
    end = blocks["95.M043 | MAN_DISPLAY_STATE_4#1"]
    reset = "65.08 | VFD2_COMM_OK_RESET#2"  # Paired rung clears M613.
    failed_read = blocks[reset] + [codes[reset]]
    for manual, latched, output in product(range(2), repeat=3):
        m = prepared(M1924=1)
        scan(m, boot)
        m.set(M1924=0, Y2=1, M321=manual, M363=latched, Y4=output, M1633=1)
        scan(m, end)
        armed = manual & latched & output
        assert m.value("R3206") == armed
        m.set(D300=0x0A07, D301=0x0403, M601=1, M602=1)
        scan(m, failed_read)
        scan(m, networks)
        assert not m.value("M613") and m.value("R2550") == 4096
        assert m.slot("poll4")["sequence"] == armed
        # Inject the later drop independently of the alarm calculation.
        m.set(Y4=0, M363=0, M1633=0)
        scan(m, end)
        assert m.slot("drop4")["sequence"] == 2 * armed
        # A later timeout without a manual run must leave the first sample intact.
        before = m.slot("poll4")
        m.set(M321=0, M613=1, D300=0x0A03)
        scan(m, failed_read)
        assert m.slot("poll4") == before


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
    check_prepare_and_poll(versions)
    for raw in versions:
        check_poll(raw, networks)
        check_recorder_gate(raw, networks)
    print("PASS: 32 contact combinations, 12 alarm cases, scoped reset, "
          "two poll sequences, 8 recorder gates per version")


if __name__ == "__main__":
    verify(*map(Path, sys.argv[1:]))

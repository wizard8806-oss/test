"""Replay the selective manual-start photo in memory, without any device I/O.

Inputs: archived r1m, candidate r1q, original r1l, Manual Reasons, home candidate.
Only the selected logic is executed. The drive responses and prior RUN are
fixtures. Simulated output bits never leave this process.
"""
from pathlib import Path
import sys

from audit_oshsky_r1m import PDW, SKM, checked, indexed
from build_oshsky_selective_hmi import record
from prepare_oshsky_home_manual import SOURCE, HOME, ROLES, build
from prepare_oshsky_manual_reasons import LABELS
from prepare_oshsky_r1q import CANDIDATE
from test_oshsky_r1q_rotation import rung
from validate_oshsky_manual_reasons import (check_objects, frame, networks, prepared,
                                           run_macro, scan, scenarios)
from verify_oshsky_manual_panel import select


def group(m, bank, first):
    return tuple(int(m.value(f"{bank}{first+i}")) for i in range(4))


def manual_io_rungs():
    # Include the saved request rejection, RUN and final output gates. No
    # remote request, fieldbus function, timer or real drive is simulated.
    extra = {f"70.{n}" for n in (*range(10, 14), *range(21, 25))}
    extra.update(f"95.{kind}{j:03}" for kind in "AW" for j in range(18, 29))
    extra.add("95.W004")
    for i in range(4):
        extra.update((f"90.{2+i:02}", f"65.CSRG{1879+i}"))
        extra.update(f"65.M{169+5*i+j}" for j in (0, 1))
        extra.update(f"65.CNF{51+7*i+j:03}" for j in (0, 1))
    return extra


def photo_cases(old, new):
    bodies = networks(old, new, manual_io_rungs())
    auto = [f"50.0{4+i}" for i in range(4)]
    assert select(old, auto) == select(new, auto)
    enabled = [rung(code) for code in select(old, auto)]
    frames, expected, banner = [], [], {}

    def model(mask=3, **inputs):
        # The photo has role 5 for pump 1, role 7 for pump 2, 0 for 3 and 4.
        m = prepared(M361=1, Y2=1, R101=50, R2100=190, R2110=300, M964=1)
        for i, apply in enumerate(enabled):
            m.set(**{f"R{720+i}": (mask >> i) & 1})
            apply(m)
        m.set(**inputs)
        return scan(m, bodies)

    def add(m, reasons, *, freq=350, quality=2, tick=True, seconds=0):
        # Use the already available snapshot. Never infer 0 Hz from a lost link.
        m.set(R2501=freq, R2505=193 if freq else 0, R2509=27401, R2511=quality)
        if tick:
            m.set(R2508=len(frames)+1)
        frames.append(frame(m, seconds=seconds))
        expected.append(list(reasons))

    # First telemetry sample is the freshness baseline.
    add(model(), (6, 40, 6, 6))

    running = (0, 1, 0, 0)
    blocked = (0, 0, 0, 1)
    for mask in range(16):
        m = model(mask)
        assert group(m, "M", 1530) == (1, 0, 1, 1)
        assert group(m, "Y", 1) == running and m.value("R2300") == 22
        assert group(m, "R", 2320) == (5*(mask & 1), 7, 5*((mask >> 2) & 1), 5*((mask >> 3) & 1))
        add(m, (6, 7, 6, 6))

    # READY / link of the three other drives cannot stop a healthy second
    # drive or change the availability of another prepared drive.
    for mask in range(64):
        states = [6, 7, 6, 6]
        changes = {}
        for bit, i in enumerate((0, 2, 3)):
            ready, link = (mask >> bit) & 1, (mask >> (bit+3)) & 1
            changes[f"X{1+i}"] = ready
            changes[f"M{610+i}"] = link
            states[i] = 2 if not ready else 3 if not link else 6
        m = model(**changes)
        assert group(m, "Y", 1) == running
        assert group(m, "M", 1530) == tuple(int(s == 6) for s in states)
        add(m, states)

    for i in range(3):
        m = model(**{f"X{5+i}": 0})
        assert m.value("R2550") == 4 >> i
        assert group(m, "M", 1530) == group(m, "Y", 1) == (0,)*4
        add(m, [13+i]*4)
        # Restoration on its own cannot restore the old manual RUN.
        m.set(**{f"X{5+i}": 1})
        scan(m, bodies)
        assert not any(group(m, "Y", 1))

    def same_photo(m, left, right):
        assert group(m, "M", 1530) == blocked
        assert group(m, "Y", 1) == running
        assert group(m, "R", 2320) == (5, 7, 0, 0)
        assert group(m, "R", 2180) == (350,)*4 and not m.value("R2550")
        assert m.value("R2551") == 0
        banner[len(frames)] = 1
        add(m, (left, 7, right, 6))

    same_photo(model(D260=6, D262=6), 4, 4)
    same_photo(model(M1620=0, M1622=0), 5, 5)
    same_photo(model(R2190=300, R2192=300), 5, 5)
    # Same four Start bits but *different* banner on a settled frame.
    for symptom, bits in ((dict(X1=0, X3=0), 160), (dict(M610=0, M612=0), 2560),
                          (dict(M1624=1, M1626=1, R2390=100, R2392=90), 24576)):
        m = model(**symptom)
        assert group(m, "M", 1530) == blocked and m.value("R2550") == bits
        banner[len(frames)] = 2
        code = {160: 2, 2560: 3, 24576: 8}[bits]
        add(m, (code, 7, code, 6))
    same_photo(model(M384=1, M386=1), 25, 27)
    same_photo(model(D3601=1, M1622=0), 21, 5)
    # A rejected press must not be parked until frequency is confirmed.
    m = model(M380=1, M382=1, M1620=0, M1622=0)
    assert group(m, "M", 380) == (0,)*4 and group(m, "Y", 1) == running
    m.set(M1620=1, M1622=1)
    scan(m, bodies)
    assert group(m, "M", 1530) == (1, 0, 1, 1) and group(m, "Y", 1) == running
    add(m, (6, 7, 6, 6))

    # Give each drive its own fault sample, then a series of fresh zeros.
    m = model(M1744=1, R2801=9, M1746=1, R2817=9)
    assert group(m, "D", 3601) == (1, 0, 1, 0)
    scan(m, bodies)
    assert group(m, "R", 3612) == (9, 0, 9, 0)
    banner[len(frames)] = 2
    add(m, (20, 7, 20, 6))
    m.set(R2801=0, R2817=0)
    for _ in range(3):
        scan(m, bodies)
        assert group(m, "R", 3612) == (0,)*4
        assert group(m, "R", 3796) == (1, 0, 1, 0)
        same_photo(m, 21, 21)

    # All local inhibits, including a fault of the running drive itself.
    for mask in range(16):
        m = model(**{f"D{3601+i}": (mask >> i) & 1 for i in range(4)})
        assert group(m, "Y", 1) == (0, int(not (mask & 2)), 0, 0)
        assert group(m, "M", 1530) == tuple(int(i != 1 and not mask & (1 << i)) for i in range(4))
        add(m, [21 if mask & (1 << i) else 7 if i == 1 else 6 for i in range(4)])

    m = model()
    add(m, (6, 38, 6, 6), freq=0, quality=1)
    add(m, (6, 40, 6, 6), freq=0, quality=0)
    add(m, (6, 40, 6, 6), freq=0, quality=2)
    add(m, (6, 40, 6, 6), freq=350, quality=1)
    add(m, (6, 40, 6, 6), freq=65535, quality=2)
    add(m, (6, 7, 6, 6))
    add(m, (6, 40, 6, 6), tick=False, seconds=3)
    add(m, (6, 38, 6, 6), freq=0, quality=1, seconds=4)
    m.set(R2395=0)
    add(m, (6, 39, 6, 6))
    m.set(R2395=2)
    add(m, (6, 26, 6, 6))

    # A measured zero is not a zero target. Reproduce one local press in
    # isolated memory, then drop the simulated input before the next pass.
    for i in range(4):
        for overrides, expected_run in (
            ({}, 1), ({f"R{2180+i}": 0}, 0), ({f"M{1620+i}": 0}, 0),
            ({f"R{2190+i}": 300}, 0), ({f"D{3601+i}": 1}, 0),
        ):
            m = prepared(R101=50, M964=1, R2110=300, **overrides)
            m.set(**{f"R{2510+i}": 1})
            scan(m, bodies)
            assert m.value(f"R{2500+i}") == 0
            assert m.value(f"M{1530+i}") == expected_run
            m.set(**{f"M{380+i}": 1})
            scan(m, bodies)
            m.set(**{f"M{380+i}": 0})
            scan(m, bodies)
            assert group(m, "Y", 1) == tuple(int(j == i and expected_run) for j in range(4))
            if expected_run:
                labels = [6]*4
                labels[i] = 38
                add(m, labels, freq=0, quality=1)

    for mode in (0, 10, 11, 12):
        for role in range(10):
            m = model(X9=0)
            m.set(R2300=mode, **{f"R{2320+i}": role for i in range(4)})
            add(m, [len(LABELS)+role]*4)
    for change, labels in (
        (dict(R2552=0), [26]*4), (dict(R2300=10), [26]*4),
        (dict(R2321=5), [6, 26, 6, 6]), (dict(R2300=99), [27]*4),
        (dict(R2300=10, R2552=0, R2320=65535), [27, 35, 28, 28]),
    ):
        m = model()
        m.set(**change)
        add(m, labels)
    return frames, expected, banner, len(enabled) + len(bodies)


def verify(base, candidate, original, manual, home):
    raw = checked(manual, SOURCE)
    check_objects(checked(original, SKM), raw)
    out = home.read_bytes()
    assert build(raw) == out
    for i in range(4):
        for page, names in [
            (1, [f"BB{40065+33*i}", f"BB{40066+33*i}", f"NE{40067+33*i}", f"ND{40068+33*i}"]),
            (7, [f"{kind}{num+28*i}" for kind, num in
                 (("BB", 9028), ("BB", 9032), ("BB", 9036), ("MD", 9012), ("NE", 9018), ("ND", 9022))])
        ]:
            for name in names:
                assert record(raw, page, name)[1] == record(out, page, name)[1]
        fld = record(out, 1, f"MD{40056+33*i}")[-1]
        assert fld[10] == fld[23] == f"LW{54604+i}#0#1#100#{54604+i}#LW#1#"
        assert fld[82+7*len(HOME)::3] == [text for text in HOME for _ in range(5)]
    old = indexed(checked(base, PDW))[1]
    new = indexed(checked(candidate, CANDIDATE))[1]
    frames, manual_labels = scenarios(networks(old, new))
    # The original fixture has role 5 on all four cards in AUTO and neutral.
    # These fixtures supply no speed telemetry. RUN must not imply 0 Hz.
    expected = [[len(LABELS)+5]*4 if line in ([11]*4, [12]*4) else
                [40 if state == 7 else state for state in line] for line in manual_labels]
    v = record(raw, 1, "MD40176")[-1]
    assert v[22] == "LW800" and v[-74::15][:2] == ["Аварий нет", "Есть авария"]
    assert record(raw, 1, "MD40176")[1] == record(out, 1, "MD40176")[1]
    more, labels, banner, count = photo_cases(old, new)
    frames.extend(more)
    expected.extend(labels)
    before = run_macro(raw, frames, home=True)
    after = run_macro(out, frames, home=True)
    for j, ((prior, rest), (words, changed)) in enumerate(zip(before, after)):
        assert rest == changed and words[:4] == prior[:4] and prior[4:] == [0]*4, j
        if j < len(manual_labels):
            assert prior[:4] == manual_labels[j], j
        elif j - len(manual_labels) in banner:
            value = banner[j-len(manual_labels)]
            assert f"W800={value}" in changed.split(), (j, value, changed[:120])
        assert words[4:] == expected[j], (j, words, expected[j])
    assert set(range(len(LABELS), len(HOME))) <= {c for line in expected for c in line}
    assert HOME[len(LABELS):len(LABELS)+10] == ROLES
    print(f"{count} shared rungs, {len(frames)} frames, {4*len(frames)} home captions. "
          "Screen 7, other local words/bits and BootAck unchanged.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    verify(*map(Path, sys.argv[1:]))

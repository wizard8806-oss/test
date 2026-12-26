"""Offline checks of the new notice group on saved four-drive projects.

No serial device, Modbus master, physical output, or complete PLC scan.
Run with r1q.pdw, Manual_Status.skm, and the builder's output directory.
"""
from copy import deepcopy
from pathlib import Path
import sys

from audit_oshsky_r1m import checked, indexed
from build_oshsky_cascade_r3 import u16
from build_oshsky_selective_hmi import qs, record
from build_oshsky_sound_transfer import address
from prepare_oshsky_frequency_notice import (DETAILS, FIELDS, HOME, LABELS, PANEL, TAG, TEXT,
                                             build_panel, build_plc)
from prepare_oshsky_r1q import CANDIDATE
from validate_oshsky_home_manual import group, manual_io_rungs, photo_cases
from validate_oshsky_manual_reasons import frame, networks, prepared, run_macro, scan, scenarios


def widgets(source, panel):
    kind = "Batch 16-Bit Unsigned Int"
    prefix = qs("OshManState") + qs(kind)
    assert panel.count(prefix + qs("18") + qs("R") + address("R", 2380)) == 1
    assert panel.count(f"OshManState#{kind}#18#R#R#2380#".encode("utf-16-be")) == 1
    for i in range(4):
        for page, first, step, pos, labels in ((1, 40056, 33, 54604, HOME), (7, 9012, 28, 54600, LABELS)):
            v = record(panel, page, f"MD{first+step*i}")[-1]
            n = len(labels) + len(TEXT)
            assert v[22] == f"LW{pos+i}" and int(v[24]) == n
            assert v[82+7*n::3] == [s for s in labels+TEXT for _ in range(5)]
        for page, ids in ((1, (40065, 40066)), (7, (9028, 9032, 9036))):
            for first in ids:
                name = f"BB{first+(33 if page == 1 else 28)*i}"
                assert record(source, page, name)[1] == record(panel, page, name)[1]


def manual_transitions(capture):
    # Simulated completions, not real drive responses. An existing RUN and
    # a request to start at a newly entered speed have different lifetimes.
    for i in range(4):
        start = f"M{380+i}"
        target, prior = f"R{2180+i}", f"R{2190+i}"
        for running in (False, True):
            for detail_index, (reason, _) in enumerate(DETAILS[:6]):
                m = prepared(R101=50, M964=1, R2110=300, R2403=i+1, R2404=350, D282=350,
                             R2509=27401, **{target: 450, prior: 450})

                def step(output=False, message=None, **data):
                    m.set(R2508=m.value("R2508")+1, **data)
                    capture(m, {} if message is None else {i: message})
                    assert group(m, "Y", 1) == tuple(int(output and j == i) for j in range(4))
                    assert group(m, "M", 360) == group(m, "Y", 1)

                step()
                if running:
                    step(True, **{start: 1})
                    step(True, **{start: 0, f"R{2500+i}": 450, f"R{2510+i}": 2})
                step(running, 8 if running else None, **{target: 350})
                step(running, 8 if running else None, **{start: int(not running)})
                assert m.value(prior) == 450 and not m.value(f"M{1530+i}")
                assert not m.value(start)
                step(False, detail_index, M1639=1, M801=1, M804=1, D287=reason)
                step(False, detail_index, M1639=0, M804=0)
                assert m.value(prior) == 450 and m.value(f"R{2380+i}") == 8
                # A new successful completion is an input, not an assumed retry.
                step(M1638=1)
                step(M1638=0)
                assert m.value(prior) == 350 and m.value(f"M{1530+i}")


def verify(base, hmi, directory):
    raw = checked(base, CANDIDATE)
    old_hmi = checked(hmi, PANEL)
    pdw = (directory / "Oshsky_Manual_Notice_OFFLINE.pdw").read_bytes()
    skm = (directory / "Oshsky_Manual_Notice_OFFLINE.skm").read_bytes()
    assert build_plc(raw) == pdw and build_panel(old_hmi) == skm
    widgets(old_hmi, skm)
    before, old = indexed(raw)
    part, new = indexed(pdw)
    assert [k for k in new if k in old] == list(old)
    assert all(new[k] == v for k, v in old.items())
    assert (len(old), len(new), u16(before["image"], 264), u16(part["image"], 264)) == (2671, 2684, 101, 37)

    # Regression against an unextended PLC. A missing marker must fall back
    # to existing captions even with arbitrary nonzero words in these slots.
    frames = scenarios(networks(old, new))[0] + photo_cases(old, new)[0]
    expected = [{} for _ in frames]
    extension = [[1, 2, 3, 4, 0] for _ in frames]
    notice_names = {f"95.SMW{n:03}" for n in range(1, 14)}
    common = set()
    for i in range(4):
        common.add(f"65.M{53+7*i:03}")
        common.update(f"65.M{104+j+3*i}" for j in range(3))
        common.update(f"65.M{123+j+10*i}" for j in range(10))
    source_logic = networks(old, new, common)
    with_notices = networks(new, new, common | notice_names)

    def capture(m, changes, **sample):
        src = scan(deepcopy(m), source_logic)
        scan(m, with_notices)
        assert src.bits == m.bits
        strip = lambda cpu: {key: val for key, val in cpu.regs.items()
                             if f"{key[0]}{key[1]}" not in FIELDS}
        assert strip(m) == strip(src)
        frames.append(frame(m, **sample))
        extension.append([*group(m, "R", 2384), m.value("R2388")])
        assert extension[-1][-1] == TAG
        expected.append(changes)

    for i in range(4):
        for j, (reason, _) in enumerate(DETAILS):
            mode_error = reason == 100
            m = prepared(R2402=i+1, R2403=i+1, M1629=int(mode_error),
                         M1639=int(not mode_error), M801=1, M804=int(reason <= 6), D287=reason)
            capture(m, {i: j})
            assert group(m, "R", 2384) == tuple(reason if k == i else 0 for k in range(4))
            assert not m.value(f"M{1530+i}") and m.value(f"R{2380+i}") == 8
            # Feed a completed recovery as an input, never a fresh Start.
            m.set(M1629=0, M1639=0, M804=0, M1638=1, R2404=350, D282=350)
            capture(m, {})
            assert not any(group(m, "R", 2384)) and not any(group(m, "Y", 1))

        m = prepared(**{f"R{2190+i}": 310})
        capture(m, {})
        assert m.value(f"R{2384+i}") == 7 and not m.value(f"M{1530+i}")
        # A prior RUN with a changing reference is a distinct warning.
        m.set(**{f"Y{1+i}": 1, f"R{2500+i}": 310, f"R{2510+i}": 2}, R2509=27401, R2508=10)
        capture(m, {})
        m.set(R2508=11)
        capture(m, {i: 8})
        m.set(X9=0, X8=1)
        capture(m, {})
        assert not any(group(m, "R", 2384))

    m = prepared(M1624=1, M1626=1, R2390=3, R2392=100, Y2=1)
    capture(m, {0: 2, 2: 7})
    assert group(m, "M", 1530) == (0, 0, 0, 1)
    capture(m, {}, link=0)
    capture(m, {})
    capture(m, {0: 2, 2: 7})
    capture(m, {}, advance=0, seconds=4)
    capture(m, {}, version=31)

    # For the sequences include the request, latch, stop and output networks
    # used in the home-screen replay, plus the stored request clear.
    common.update(manual_io_rungs())
    common.update(f"70.{n}" for n in (*range(14, 21), 32))
    source_logic = networks(old, new, common)
    with_notices = networks(new, new, common | notice_names)
    manual_transitions(capture)

    normal = run_macro(old_hmi, frames, home=True)
    output = run_macro(skm, [a+b for a, b in zip(frames, extension)], home=True, notice=True)
    for n, ((old_lines, old_data), (lines, data)) in enumerate(zip(normal, output)):
        assert data == old_data, n
        wanted = old_lines.copy()
        for i, index in expected[n].items():
            wanted[i], wanted[4+i] = len(LABELS)+index, len(HOME)+index
        assert lines == wanted, (n, old_lines, wanted, lines, extension[n])
    print(f"{len(old)} unchanged networks, {len(new)-len(old)} diagnostic networks, "
          f"{len(frames)} paired frames, {len(frames)*8} lines, outputs unchanged.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    verify(*map(Path, sys.argv[1:]))

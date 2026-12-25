"""Check the r1l Start bindings against the saved r1m and r1q permit rungs.

Only a snapshot of input and display logic in memory. No commands, output
coils, communications, full scan, or simulation of SKTool touch handling.
Run with the saved r1m.pdw, r1q.pdw and r1l.skm in that order.
"""
from pathlib import Path
import sys

from audit_oshsky_r1m import PDW, SKM, checked, indexed, short
from build_oshsky_selective_hmi import record
from prepare_oshsky_r1q import CANDIDATE
from validate_oshsky_stop4_capture import CPU


CAPTIONS = (
    "Ожидается ручной режим", "Задайте 10–50 Гц", "Нет READY ПЧ",
    "Нет связи с ПЧ", "Подготовка режима ПЧ", "Передача частоты",
    "Готов к пуску", "Работает", "Ошибка. Повторите подготовку",
)


def panel(raw, i):
    for page, name in [(1, 40065 + 33*i), (7, 9028 + 28*i)]:
        fields = record(raw, page, f"BB{name}")[-1]
        assert fields[22].startswith(f"M{1530+i}#1#2#1#{1530+i}#M#0#")
        assert fields[42] == fields[48] == f"M{380+i}"
        assert fields[1].startswith("LB60107#") and fields[10].startswith("R2329#")
    labels = record(raw, 7, f"MD{9012+28*i}")[-1]
    assert labels[22] == f"R{2380+i}"
    for k, label in enumerate(CAPTIONS):
        assert labels[145+15*k:160+15*k:3] == [label] * 5


def snapshot(codes, i, **changes):
    # The arm, link, acknowledged mode/frequency and safety state are
    # independent inputs. Their own histories cannot be inferred here.
    m = CPU()
    m.set(X9=1, M331=1, M210=1, M221=1, R2329=27110, R2498=27110, R2499=27110)
    for family, start, value in (
        ("X", 1, 1), ("M", 610, 1), ("M", 710, 1), ("M", 1620, 1),
        ("D", 260, 8), ("R", 2180, 350), ("R", 2190, 350),
    ):
        m.set(**{f"{family}{start+i}": value})
    m.set(**changes)
    for code in codes:
        m.execute(code)
    return m.value("R2300"), int(m.value(f"M{1530+i}")), m.value(f"R{2380+i}")


def select(source, names):
    rows = [(short(k), body) for k, body in source.items() if short(k) in names]
    assert [name for name, _ in rows] == names
    return [body for _, body in rows]


def check_arm(source):
    # T51 is a binary input here. No physical switching or timing is modelled.
    codes = select(source, [f"30.{j:02}" for j in (1, 2, 3, 4, 7, 11, 12)])
    m = CPU()
    m.set(M210=1)
    for auto, manual, timer, armed, permit in (
        (0, 0, 1, 1, 0), (1, 0, 0, 0, 0),
        (0, 0, 0, 0, 0), (0, 1, 0, 0, 0),
        (0, 0, 1, 1, 0), (0, 1, 0, 1, 1),
    ):
        m.set(X8=auto, X9=manual, T51=timer)
        for _ in range(2):
            for code in codes:
                m.execute(code)
        assert (m.value("M331"), m.value("M321")) == (armed, permit)
    return codes


def check_confirmation(source, i):
    # A PLC reply can contain a valid setpoint alongside the startup sentinel.
    # Drive acknowledgement is an input. No request is formed or transmitted.
    boot, store = select(source, [f"65.M{30+i:03}", f"65.M{123+10*i}"])
    m = CPU()
    feedback = f"R{2190+i}"
    m.set(M1924=1, **{feedback: 500})
    m.execute(boot)
    assert m.value(feedback) == 32768
    m.set(M1924=0, R2403=i+1, R2404=350)
    for done, ready, expected in [(0, 1, 32768), (1, 0, 32768), (1, 1, 350)]:
        m.set(M1638=done, M1600=ready)
        m.execute(store)
        assert m.value(feedback) == expected
    m.set(M1600=0, M1638=0)
    m.execute(boot)
    m.execute(store)
    assert m.value(feedback) == 350
    return boot, store


def rungs(source, i):
    # Read the final mode and status after propagating the selected contacts.
    names = ["30.01", "30.02", "30.03", "30.07", "65.M046",
             f"65.M{47+7*i:03}", f"65.M{48+7*i:03}", f"65.CSR{84+2*i:03}",
             f"65.M{167+5*i}", f"65.CSRG{1875+i}", f"65.M{168+5*i}", "95.048"]
    names.extend(f"95.{j:03}" for j in range(51, 59))
    names.extend(f"95.M{j+12*i:03}" for j in range(6, 16))
    return select(source, names)


def verify(old, candidate, hmi):
    source = indexed(checked(old, PDW))[1]
    new = indexed(checked(candidate, CANDIDATE))[1]
    raw = checked(hmi, SKM)
    assert check_arm(source) == check_arm(new)
    total = 0
    for i in range(4):
        panel(raw, i)
        assert check_confirmation(source, i) == check_confirmation(new, i)
        codes = rungs(source, i)
        assert codes == rungs(new, i)
        cases = [
            ({}, (21, 1, 6)),
            ({"M331": 0}, (20, 0, 0)),
            ({"M210": 0}, (20, 0, 0)),
            ({"M221": 0}, (21, 0, 0)),
            ({"X9": 0}, (0, 0, 0)),
            ({"X8": 1}, (90, 0, 0)),
            ({f"R{2180+i}": 0}, (21, 0, 1)),
            ({f"X{1+i}": 0}, (21, 0, 2)),
            ({f"M{610+i}": 0}, (21, 0, 3)),
            ({f"X{1+i}": 0, f"M{610+i}": 0}, (21, 0, 2)),
            ({f"M{710+i}": 0}, (21, 0, 4)),
            ({f"R{2190+i}": 32768}, (21, 0, 5)),
            ({f"M{1620+i}": 0}, (21, 0, 5)),
            ({f"Y{1+i}": 1}, (22, 0, 7)),
            ({f"M{1624+i}": 1}, (21, 0, 8)),
            ({f"D{3601+i}": 1}, (21, 0, 0)),
        ]
        for args, expected in cases:
            actual = snapshot(codes, i, **args)
            assert actual == expected, (i+1, args, actual, expected)
            total += 1
    print(f"r1l: 8 Start bindings, 4 status fields. r1m/r1q same selected rungs, "
          f"4 confirmations, 6 selector states and {total} cases.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Use Python without -O")
    verify(*map(Path, sys.argv[1:]))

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
from validate_oshsky_sound_rearm import SoundCPU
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
    assert record(raw, 7, f"NE{9018+28*i}")[-1][48] == f"R{2180+i}"
    assert record(raw, 7, f"ND{9022+28*i}")[-1][48] == f"R{2420+i}"
    mask = record(raw, 7, f"MD{9024+28*i}")[-1]
    assert mask[22] == f"R{2394+i}" and (mask[96], mask[111]) == ("—", "")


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


def rung_names(i):
    # Read the final mode and status after propagating the selected contacts.
    names = ["30.01", "30.02", "30.03", "30.07", "65.M046",
             f"65.M{47+7*i:03}", f"65.M{48+7*i:03}", f"65.CSR{84+2*i:03}",
             f"65.M{167+5*i}", f"65.CSRG{1875+i}", f"65.M{168+5*i}", "95.048"]
    names.extend(f"95.{j:03}" for j in range(51, 59))
    names.extend(f"95.M{j+12*i:03}" for j in range(6, 16))
    return names


def rungs(source, i):
    return select(source, rung_names(i))


def check_manual_group(source, new, raw):
    """Compare all four captions and the drive alarms in one partial scan."""
    title = record(raw, 7, "Text9006")[-1]
    assert title[39].startswith("Переключатель шкафа: РУЧНОЙ.")
    assert "R2300" not in title[2] and "LB2000" not in title[2]
    assert "LB2000 ON" in record(raw, 1, "Text40040")[-1][2]
    # Native navigation targets are zero-based. The review path only uses
    # screen buttons, separate from drive selection and reset.
    for page, button, label, target in ((7, "SB9134", "Аварии", 9),
                                        (9, "SB63010", "История ПЧ", 25)):
        fields = record(raw, page, button)[-1]
        assert fields[154] == label and int(fields[48]) == target - 1
    role = record(raw, 1, "MD40056")[-1]
    assert (role[22], role[227], role[272]) == ("R2320", "Подготовка роли", "Ожидание режима")
    needed = {name for i in range(4) for name in rung_names(i)}
    needed.update(("20.01", "20.03", "65.CSR013", "65.53", "65.62",
                   "65.M123", "65.M124", "65.M126", "70.01–70.04", "95.AI21",
                   "95.W003", "95.W030", "95.W031", "65.CNF051"))
    for i in range(4):
        needed.update((f"65.M{49+7*i:03}", f"95.M{16+12*i:03}", f"95.M{17+12*i:03}"))
    # Only the NOT_READY and NO_LINK bits of the low alarm word.
    needed.update(f"95.{kind}{n:03}" for kind in ("A", "W") for n in range(10, 18))
    needed.update(f"95.{n}" for n in range(116, 125))
    order = [short(k) for k in source if short(k) in needed]
    assert set(order) == needed
    codes = select(source, order)
    assert codes == select(new, order)

    def scan(m, **inputs):
        m.set(**inputs)
        for code in codes:
            m.execute(code)
        # Station mode, messages 1/2, Start 1, role 1, reply visibility 1, inhibit 1.
        return tuple(int(m.value(k)) for k in (
            "R2300", "R2380", "R2381", "M1530", "R2320", "R2394", "R3796"))

    def prepared():
        m = SoundCPU()
        m.set(X9=1, M331=1, X5=1, X6=1, X7=1, R101=20, R2329=27110, R2498=27110, R2499=27110,
              X1=1, M404=1, M610=1, M710=1, D260=8, R2180=350, R2403=1, R2404=350,
              D282=350, R2181=350, R2182=350, R2183=350)
        # Only drive 1 is powered. Model absent READY and lost links at the
        # input boundary, without simulating bus delays or cabinet wiring.
        for i in range(1, 4):
            m.set(**{f"X{1+i}": 0, f"M{610+i}": 0, f"R{2420+i}": 32768})
        # Inject a completed transfer. R2420 is the displayed reply. R2190
        # is a separate, internal comparison value, invisible in the clip.
        assert scan(m, M1638=1) == (21, 6, 2, 1, 5, 1, 0)
        assert m.value("R2420") == m.value("R2190") == 350
        assert m.value("R2552") == 1 and m.value("R2550") == (14 << 5) | (14 << 9)
        for i in range(1, 4):
            assert m.value(f"R{2380+i}") == 2
            assert m.value(f"R{2394+i}") == m.value(f"M{1530+i}") == 0
        m.set(M1638=0)
        return m

    # Vary the three other READY and link signals independently while
    # holding drive 1 prepared. No alarm from a neighbour alone inhibits it.
    for ready in range(8):
        for linked in range(8):
            m = prepared()
            for i in range(3):
                m.set(**{f"X{2+i}": (ready >> i) & 1, f"M{611+i}": (linked >> i) & 1})
            scan(m)
            assert m.value("R2550") == ((7 ^ ready) << 6) | ((7 ^ linked) << 10)
            assert m.value("M1530") and m.value("R2380") == 6

    blocked = (21, 0, 2, 0, 5, 1, 1)
    for inputs, expected in (
        ({"D3601": 1}, blocked),
        ({"M311": 1}, (21, 0, 2, 0, 5, 1, 0)),
        ({"M384": 1}, (21, 0, 2, 0, 5, 1, 0)),
        ({"M696": 1, "D251": 1}, (21, 0, 2, 0, 8, 1, 0)),
        ({"M331": 0}, (20, 0, 0, 0, 5, 0, 0)),
        ({"R101": 1200}, (21, 0, 0, 0, 5, 0, 0)),
        ({"R2190": 32768}, (21, 5, 2, 0, 5, 1, 0)),
        ({"M1620": 0}, (21, 5, 2, 0, 5, 0, 0)),
        ({"X1": 0}, (21, 2, 2, 0, 1, 0, 0)),
        ({"M610": 0}, (21, 3, 2, 0, 2, 0, 0)),
    ):
        actual = scan(prepared(), **inputs)
        assert actual == expected, (inputs, actual, expected)

    m = prepared()
    assert scan(m, X9=0)[:4] == (0, 0, 0, 0)
    assert m.value("R2552") == 0

    # A fresh nonzero fault latches near the end of the selected sequence.
    # Later zero readings alone leave the inhibit and the default caption.
    m = prepared()
    scan(m, M1744=1, R2801=1)
    assert m.value("D3601") == 1
    for _ in range(3):
        assert scan(m, R2801=0) == blocked


def verify(old, candidate, hmi):
    source = indexed(checked(old, PDW))[1]
    new = indexed(checked(candidate, CANDIDATE))[1]
    raw = checked(hmi, SKM)
    assert check_arm(source) == check_arm(new)
    check_manual_group(source, new, raw)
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
          f"4 confirmations, 6 selector states, {total} cases and 64 neighbour READY/link combinations.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Use Python without -O")
    verify(*map(Path, sys.argv[1:]))

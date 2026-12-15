"""Exercise boot and diagnostic bodies offline, optionally from two actual PDWs."""
import sys
import unittest
from pathlib import Path

from audit_oshsky_r1m import indexed
from build_cascade_r10 import r
from prepare_oshsky_r1p import FIELD, plan
from validate_drive_reset_r15 import Machine


def snapshot(version, mask, gate):
    removed, zeros, before, after = plan()
    m = Machine()
    for i, relay in enumerate((1807, 1808, 1810, 1811, 1812)):
        m.bits["M", relay] = bool(mask & (1 << i))
    m.put(r(2671), 1234)
    for i in range(3593, 3603):
        m.put(r(i), 0x5000 + i)
    m.bits["M", 1924] = True
    if version == "r1n":
        for key, code in removed.items():
            if key.startswith("96.L"):
                m.execute(code)
    m.bits["M", 1924] = False
    m.bits["M", 1894] = gate
    capture = {**zeros, FIELD: after}
    if version == "r1n":
        capture.update({k: v for k, v in removed.items() if k.startswith("96.AR")})
        capture[FIELD] = before
    for key in sorted(capture):
        m.execute(capture[key])
    return [m.get(r(i)) for i in range(3593, 3603)]


def replay(code, mask, status, event):
    m = Machine()
    for i, relay in enumerate((1807, 1808, 1810, 1811, 1812)):
        m.bits["M", relay] = bool(mask & (1 << i))
    for n in range(3560, 3610):
        m.put(r(n), 0x5000 + n)
    for n, value in ((3560, 27427), (3561, 65535-27427), (3562, status),
                     (3604, 1), (2671, 1234)):
        m.put(r(n), value)
    for n in range(2660, 2670):
        m.put(r(n), n)
    m.regs["D", 1320], m.regs["D", 1321] = 0x1234, 0x5678
    m.bits["M", 1924] = True
    m.bits["M", 1801] = event
    m.bits["M", 1803] = True
    m.bits["M", 2008] = True
    for body in code:
        m.execute(body)
    return {n: m.get(r(n)) for n in range(3560, 3610)}


def compare_capture(baseline, candidate):
    remove = plan()[0]
    programs = []
    for path, count in ((baseline, 163), (candidate, 152)):
        _, codes = indexed(Path(path).read_bytes())
        selected = [body for key, body in codes.items() if key.startswith("96.AR") or key in remove]
        if len(selected) != count:
            raise ValueError("Unexpected diagnostic scope")
        programs.append(selected)
    for mask in range(32):
        for status, event in ((0, False), (0, True), (1, False), (2, True)):
            old, new = [replay(code, mask, status, event) for code in programs]
            if old != new:
                raise ValueError(f"Different record at mask={mask}, status={status}, event={event}")
            expected = {3562: 2 if event else 0}
            if event and not status:
                expected.update({3583: 2660, 3585: 2661, 3586: 2662, 3593: 2669,
                                 3594: 0, 3595: 0x1234, 3596: 0x5678, 3602: 1})
                expected.update({n: 0 for n in range(3597, 3602)})
            else:
                expected.update({n: 0x5000+n for n in range(3583, 3603)})
            if any(new[n] != v for n, v in expected.items()):
                raise ValueError("Incorrect status, stale event data or overwritten previous record")
    print("PASS 128 paired replays of R3560..R3609 from the two saved programs")


class CaptureTests(unittest.TestCase):
    def test_six_fields_overwritten_only_on_event(self):
        for gate in (False, True):
            expected = [0 if gate and (i == 3594 or 3597 <= i <= 3601)
                        else 0x5000 + i for i in range(3593, 3603)]
            for mask in range(32):
                with self.subTest(gate=gate, mask=mask):
                    for version in ("r1n", "r1p"):
                        self.assertEqual(snapshot(version, mask, gate), expected)

    def test_scope(self):
        removed, zeros, before, after = plan()
        self.assertEqual((len(removed), sum(map(len, removed.values()))), (11, 78))
        self.assertEqual(sorted(zeros), [f"96.AR{i}" for i in range(148, 158, 2)])
        self.assertEqual((before[:2], before[-2:]), (after[:2], after[-2:]))
        self.assertEqual(len(before), len(after))


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--compare":
        compare_capture(*sys.argv[2:])
    else:
        unittest.main()

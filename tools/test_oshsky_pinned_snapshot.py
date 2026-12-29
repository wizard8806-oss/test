"""Exercise an offline r1q copy and a separate reader model. No device I/O.

python3 -B tools/test_oshsky_pinned_snapshot.py <private r1q copy>
"""
import argparse
from pathlib import Path
import unittest

from oshsky_gateway_lab.snapshot import Banks, reuse_trials


def row(i):
    # Only generation, pressure and frequency change, as in compact_trials.
    return (5, 100 + i, 232 + i, 1, 0, 287 + i, 2, 0)


def replay(path):
    from audit_oshsky_r1m import u16
    from test_oshsky_r1q import network_inventory, replay_recorders, rotation
    from test_oshsky_r1q_ports import (
        CANDIDATE, SETUP, bus_audit, check_clocks, check_inventory, check_setup,
        checked, dependencies, indexed, opc_words,
    )
    from validate_oshsky_stop4_capture import CPU

    raw = checked(path, CANDIDATE)
    part, codes = indexed(raw)
    used, free = (u16(part["image"], offset) for offset in (262, 264))
    print("program words", used, "free", free)
    bus = bus_audit(codes, part["records"], include_sources=True)
    readers, writers = dependencies(codes, bus)
    opc = opc_words()
    check_inventory(readers, writers, opc)
    check_setup(codes[SETUP])
    check_clocks(codes, writers, opc)
    cases = replay_recorders(network_inventory(raw)[2], rotation(raw))
    print("networks", len(codes), "tables", bus["romTableCount"],
          "workers", bus["workerCount"], "recorder cases", len(cases))

    # Execute only the saved display rungs, in file order. Inject processed
    # inputs. Generation, session and ages are synthetic model fields.
    fields = ("R2302", "R2303", "R2308", "R2501", "R2511")
    targets = set.union(*(writers[name] for name in fields))
    selected = [name for name in codes if name in targets]
    print("display writers", [len(writers[key]) for key in fields])
    if len(selected) != 8 or selected[0] not in writers["R2501"]:
        raise ValueError("review display writers")
    cpu = CPU()
    rows = []
    for i in range(9):
        _, _, pressure, _, _, hz, _, _ = row(i)
        cpu.set(M1745=1, M1749=1, R2811=hz, R2814=hz, R101=pressure, R130=1, M102=1)
        for name in selected:
            cpu.execute(codes[name])
            if i and name == selected[0]:
                if (cpu.value("R2302"), cpu.value("R2501")) != (rows[-1][2], hz):
                    raise ValueError("unexpected intermediate values")
        p, pq, channel, f, fq = map(cpu.value, fields)
        observed = (5, 100 + i, p, pq, 0, f, fq, 0)
        if channel != 1 or observed != row(i):
            raise ValueError("unexpected completed display values")
        rows.append(observed)
    print("display samples", len(rows), "intermediate cuts", len(rows) - 1)
    for size in (2, 3):
        for release in (0, 3, None):
            print(size, release, dict(reuse_trials(rows, size, release_after=release)))
    if checked(path, CANDIDATE) != raw:
        raise ValueError("input changed")


class PinnedSnapshot(unittest.TestCase):
    def test_reusing_a_fixed_index_is_unsafe(self):
        rows = [row(i) for i in range(9)]
        for size, mixed, early in ((2, 11695, 11475), (3, 10701, 10119)):
            self.assertEqual(reuse_trials(rows, size, release_after=0)["mixed"], mixed)
            self.assertEqual(reuse_trials(rows, size, release_after=3)["mixed"], early)
            held = reuse_trials(rows, size)
            self.assertEqual((held["total"], held["changed"], held["mixed"]), (12870, 0, 0))
            self.assertEqual(held["skipped"] > 0, size == 2)

    def test_only_one_reader_and_no_stale_release(self):
        banks = Banks(2, row(0))
        first = banks.begin()
        with self.assertRaisesRegex(ValueError, "busy"):
            banks.begin()
        banks.finish(first)  # confirmed abort before the first word
        second = banks.begin()
        self.assertEqual(first[1], second[1])
        with self.assertRaisesRegex(ValueError, "stale"):
            banks.finish(first)
        self.assertTrue(banks.publish(row(1)))
        self.assertFalse(banks.publish(row(2)))
        banks.finish(second)
        self.assertTrue(banks.publish(row(3)))

    def test_prolonged_capture_does_not_stall_three_banks(self):
        banks = Banks(3, row(0))
        for start in range(0, 300, 3):
            held = banks.begin()
            for i in range(start + 1, start + 4):
                self.assertTrue(banks.publish(row(i)))
                self.assertEqual(banks.data[banks.current], row(i))
                self.assertEqual(banks.data[held[1]], row(start))
            banks.finish(held)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("copy", type=Path)
    replay(parser.parse_args().copy)

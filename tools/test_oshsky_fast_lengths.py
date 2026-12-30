"""Offline size budget for one RTU FC03 stream. No connection or real requests.

All frame boundaries and complete prior histories are simulator inputs.
A schedule counts distinct possible response sizes, not the number of ways
to encode the same size, and does not assert that real readings are fresh.
"""
import csv
from math import prod
import struct
import unittest

from check_oshsky_pressure_pair import BINDINGS, blocks
from oshsky_gateway_lab.association import SIZES
from oshsky_gateway_lab.pressure_retry import Lengths
from oshsky_gateway_lab.zero_stream import Rejected, crc16, valid_crc

GROUPS = dict(blocks({}))
V4 = frozenset(SIZES)


def sizes(group, first, last):
    """Every contiguous subrange of one known V4 group covering both endpoints."""
    stop = group + GROUPS[group]
    if not group <= first <= last < stop:
        raise ValueError("outside one group")
    return frozenset(5 + 2 * (end - start)
                     for start in range(group, first + 1)
                     for end in range(last + 1, stop + 1))


def split_history():
    with BINDINGS.with_name("fc03.csv").open(encoding="utf-8-sig") as f:
        return frozenset(5 + 2 * int(r["words"]) for r in csv.DictReader(f)
                         if r["scheme"] == "split")


# One contiguous read per coherent group. Keep the same counter + feedback
# version check as in the earlier recovery sample. Also test the bare counter.
TICK = sizes(2840, 2840, 2850)
BARE = sizes(2840, 2840, 2840)
SCHEMA = sizes(2329, 2329, 2329)
PRESSURE_RUN = sizes(2300, 2302, 2308)
FREQUENCIES = sizes(2498, 2500, 2513)
ALARMS_MAP = sizes(2550, 2550, 2554)
ALARMS_ONLY = sizes(2550, 2550, 2551)
DRIVE_STATES = sizes(2800, 2800, 2824)
FAULTS = sizes(3610, 3610, 3627)

SUMMARY = (TICK, SCHEMA, PRESSURE_RUN, FREQUENCIES, ALARMS_MAP, TICK)
DETAIL = SUMMARY[:-1] + (FAULTS, TICK)
WITH_STATES = DETAIL[:-1] + (DRIVE_STATES, TICK)
# Sensitivity analysis only. These shapes do not require either map check.
PARTIAL = (TICK, PRESSURE_RUN, FREQUENCIES, ALARMS_ONLY, TICK)


def schedules(groups, history):
    """Enumerate in wire order, spending a size even on a lost attempt."""
    prior = Lengths(history).used

    def extend(i, used, path):
        if i == len(groups):
            yield path
            return
        for size in sorted(groups[i] - used):
            yield from extend(i + 1, used | {size}, path + (size,))

    yield from extend(0, prior, ())


def fixture(*words):
    body = struct.pack(f">BBB{len(words)}H", 1, 3, 2 * len(words), *words)
    return body + struct.pack("<H", crc16(body))


def read_fixture(frame, expected, history):
    """One intact simulated frame at a known boundary, no search in a buffer."""
    if (len(frame) != expected or expected in Lengths(history).used
            or frame[:3] != bytes((1, 3, expected - 5)) or not valid_crc(frame)):
        raise Rejected("ambiguous or damaged")
    return struct.unpack(f">{(expected - 5) // 2}H", frame[3:-2])


def summary_bits(frame, history):
    lo, hi, _, _, version = read_fixture(frame, 15, history)
    if version != 32:
        raise Rejected("map")
    return lo | ((hi & 255) << 16)


class FastLengths(unittest.TestCase):
    def test_group_bounds(self):
        self.assertEqual(tuple(5 + 2 * n for n in GROUPS.values()), SIZES)
        self.assertEqual(len(V4), 12)
        self.assertEqual(split_history() - V4, {21, 33})
        self.assertEqual(PRESSURE_RUN, {19, 21, 23})
        self.assertEqual(FREQUENCIES, {33, 35, 37})
        self.assertEqual((SCHEMA, ALARMS_MAP, FAULTS), ({7}, {15}, {41}))
        self.assertEqual(TICK, {27, 29, 31, 33, 35, 37, 39})
        self.assertEqual(sizes(2300, 2300, 2308), {23})
        with self.assertRaises(ValueError):
            sizes(2300, 2302, 2329)

    def test_office_size_sets(self):
        # Exact candidate lengths reported by the second lab. These are
        # alternative profiles, not successive additions to a single plan.
        tick = {33, 35, 37, 39}
        six = (tick, ALARMS_MAP, PRESSURE_RUN, {33}, FAULTS, tick)
        seven = (tick, ALARMS_MAP, PRESSURE_RUN, FREQUENCIES, FAULTS, DRIVE_STATES, tick)
        remote = set(range(13, 26, 2))
        reset = set(range(33, 46, 2))
        nine = six[:-1] + (SCHEMA, remote, reset, tick)
        ten = nine[:-1] + (sizes(2360, 2360, 2360), tick)
        self.assertIn((35, 15, 23, 33, 41, 37), schedules(six, set()))
        for groups, total, distinct in ((six, 48, 18), (seven, 288, 108),
                                        (nine, 2352, 270), (ten, 2352, 0)):
            self.assertEqual(prod(map(len, groups)), total)
            plans = list(schedules(groups, set()))
            self.assertEqual(len(plans), distinct)
            self.assertIsNone(next(schedules(groups, V4), None))
            for plan in plans:
                self.assertIsNone(next(schedules(groups, plan), None))

    def test_first_and_next(self):
        for groups in (SUMMARY, DETAIL):
            first = list(schedules(groups, set()))
            self.assertEqual(len(first), 270)
            for plan in first:
                self.assertEqual(len(set(plan)), len(groups))
                self.assertIsNone(next(schedules(groups, plan), None))
            self.assertIsNone(next(schedules(groups, V4), None))
            self.assertIsNone(next(schedules(groups, V4 | split_history()), None))
            with self.assertRaises(Rejected):
                next(schedules(groups, None))

    def test_states_are_separate_from_the_run_command(self):
        # R2800, R2808, R2816 and R2824. Requiring the adjacent raw fault
        # words too would also require R2825, reducing the choice to 57.
        self.assertEqual(DRIVE_STATES, {55, 57})
        self.assertEqual(sizes(2800, 2800, 2825), {57})
        first = list(schedules(WITH_STATES, set()))
        self.assertEqual(len(first), 540)
        for plan in first:
            self.assertIsNone(next(schedules(WITH_STATES, plan), None))
        self.assertIsNone(next(schedules(WITH_STATES, V4), None))

    def test_single_loss_at_each_position(self):
        # Require a new length for the lost reply but let all later positions
        # change. Do not reuse a successful size within the same cycle.
        for groups, recoverable in ((SUMMARY, [1, 0, 1, 1, 0, 1]),
                                    (DETAIL, [1, 0, 1, 1, 0, 0, 1]),
                                    (WITH_STATES, [1, 0, 1, 1, 0, 0, 1, 1])):
            for plan in schedules(groups, set()):
                retry = [next(schedules(groups[i:], plan[:i + 1]), None) is not None
                         for i in range(len(groups))]
                self.assertEqual(retry, recoverable)

    def test_partial_without_map_not_eligible(self):
        for prior, count in ((V4, 48), (V4 | split_history(), 6)):
            plans = list(schedules(PARTIAL, prior))
            self.assertEqual(len(plans), count)
            for plan in plans:
                self.assertEqual(plan[3], 11)
                self.assertIsNone(next(schedules(PARTIAL, prior | set(plan)), None))
            # Even splitting the map word from the two alarm words cannot
            # assign them distinct sizes in an old V4 stream.
            self.assertEqual(sizes(2550, 2554, 2554) - prior, {11})
            self.assertIsNone(next(schedules((ALARMS_ONLY, sizes(2550, 2554, 2554)), prior), None))

    def test_even_with_more_choices_for_tick(self):
        for groups in (SUMMARY, DETAIL):
            wide = (BARE,) + groups[1:-1] + (BARE,)
            self.assertEqual(sum(1 for _ in schedules(wide, set())), 1404)
            self.assertIsNone(next(schedules(wide, V4), None))
            self.assertIsNone(next(schedules(wide * 2, set()), None))

    def test_one_delayed_reply_suffices(self):
        # A late "no alarms" reply can hide a new VFD4 communication alarm.
        # These are different simulated source events with a valid map and CRC.
        old = fixture(0, 0x3F00, 0, 0, 32)
        current = fixture(4096, 0x3F00, 0, 0, 32)
        self.assertTrue(valid_crc(old) and valid_crc(current))
        self.assertEqual(summary_bits(current, set()), 4096)
        self.assertEqual(summary_bits(old, set()), 0)  # forgetting history
        for f in (old, current):
            with self.assertRaises(Rejected):
                summary_bits(f, {15})
        for f in (current[:-1], old[:-1] + bytes([old[-1] ^ 1]), fixture(0, 0, 0, 0, 31)):
            with self.assertRaises(Rejected):
                summary_bits(f, set())

    def test_old_pressure_run_and_frequency_replies(self):
        for group, values in (
            (PRESSURE_RUN, (278, 1, 2, 0, 2, 0, 1)),
            (FREQUENCIES, (0, 371, 0, 0, 0, 0, 0, 0, 94, 27401, 1, 2, 1, 1)),
        ):
            for size in group:
                words = (0,) * ((size - 5) // 2 - len(values)) + values
                delayed = fixture(*words)
                self.assertEqual(read_fixture(delayed, size, set()), words)
                for target in group:
                    with self.assertRaises(Rejected):
                        read_fixture(delayed, target, {size})


if __name__ == "__main__":
    unittest.main()

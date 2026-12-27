"""Verify the evening comparison from derived timing data only.

Times are milliseconds after 21:44:00 on the office PC. The Client times
have one-second resolution. This does not simulate device or OPC behavior.
Run from a checkout with python3 -B timing.py. Uses the archived FC03 order.
"""
import csv
from itertools import pairwise
from pathlib import Path

# Sample time and cumulative PLC seconds since the first observation.
KUT = [
    (34465, 0), (40931, 6), (47431, 13), (75998, 41), (82409, 48),
    (114346, 80), (120689, 86), (128209, 93), (134808, 100), (164407, 130),
    (171006, 136), (200412, 166), (206826, 172), (213238, 178),
]
BENCH = [
    33101, 39533, 46099, 52702, 59331, 65999, 72615, 79164, 85669, 92161,
    98781, 105343, 112019, 118570, 126533, 133411, 139908, 146640, 153631, 160242,
    166808, 173541, 180038, 186670, 193273, 199772, 206404, 213303,
]
SERVICE = [
    35000, 41000, 47000, 52000, 58000, 64000, 70000, 75000, 81000, 87000,
    92000, 98000, 104000, 110000, 115000, 121000, 127000, 133000, 138000, 144000,
    150000, 155000, 161000, 167000, 173000, 179000, 184000, 190000, 196000, 201000,
    207000, 213000,
]
DRIVE_HZ = [
    (33335, 0.0), (39751, 0.0), (46133, 0.0), (74829, 21.2), (81228, 23.1),
    (87547, 25.1), (113177, 28.2), (119442, 28.9), (126957, 29.6), (133557, 30.0),
    (163222, 28.5), (169679, 28.0), (199171, 0.0), (205637, 0.0), (212003, 0.0),
]
PRESSURE_BAR = [
    (32534, 2.16), (38867, 2.14), (45298, 2.16), (73962, 2.26), (80367, 1.68),
    (86773, 2.3), (112318, 2.5), (118592, 2.54), (126110, 2.6), (132697, 2.64),
    (149743, 2.8), (162306, 2.82), (168825, 2.8), (198303, 2.88), (204755, 2.88),
    (211172, 2.88),
]
CLIENT = [173000, 176000, 209000]

# Gateway request time, MasterOPC one-byte Rx, error and next Tx,
# Gateway next request time. Same two logs, separate time stamps.
EVENTS = [
    (50649, 50931, 61356, 61367, 61367),
    (61631, 61830, 72150, 72166, 72165),
    (87813, 88081, 98480, 98498, 98498),
    (99818, 100080, 110463, 110476, 110476),
    (137427, 137443, 147931, 147942, 147942),
    (150025, 150077, 160496, 160509, 160509),
    (175181, 175424, 185723, 185740, 185739),
    (186022, 186073, 196464, 196479, 196479),
]


# Last valid lengths before each failure, first Gateway portion,
# delay until local listening resumed, then until the next request (ms).
PREFIXES = [
    ([39, 9, 17, 41, 25, 45, 13, 57], 46, 10686, 32),
    ([13], 1, 10502, 32),
    ([45, 57, 9, 23, 7, 7, 33, 15], 8, 10633, 52),
    ([13, 57, 45, 57], 8, 10627, 31),
    ([7, 57, 39, 9, 17, 41, 25, 45], 1, 10489, 26),
    ([13, 57, 45, 57, 9, 23, 7], 1, 10450, 34),
    ([41, 25, 45, 13, 57, 45, 57, 9], 22, 10525, 33),
    ([13], 1, 10428, 29),
]


# Gateway portions (byte count, ms after send). Only the sizes are known.
PORTIONS = [
    [(46, 280), (1, 451), (1, 3410)],
    [(1, 188), (57, 361)],
    [(8, 268), (1, 2414), (1, 6367)],
    [(8, 262), (1, 5394)],
    [(1, 16), (13, 287), (1, 1670)],
    [(1, 52), (7, 292), (1, 6900)],
    [(22, 243), (1, 1730), (1, 10475)],
    [(1, 51), (57, 285), (1, 1524)],
]


def grouped_size(parts, silence):
    # Same hypothetical silence separator as in the earlier daytime check.
    # No byte filtering or inference about the actual driver.
    size, previous = parts[0]
    for n, time in parts[1:]:
        if time - previous > silence:
            break
        size += n
        previous = time
    return size


def cycle_map():
    source = Path(__file__).resolve().parents[1] / "oshsky-antenna-50684ff/replay/fc03.csv"
    with source.open(encoding="utf-8", newline="") as stream:
        rows = [(int(r["pdu"]), int(r["words"])) for r in csv.DictReader(stream)
                if r["scheme"] == "base"]
    cycle = rows[:18]
    assert rows == cycle * 3 and cycle[12][0] == 2840
    return cycle


def positions():
    lengths = [5 + 2 * n for _, n in cycle_map()]
    result = []
    for event, (prefix, portion, wait, resume) in zip(EVENTS, PREFIXES, strict=True):
        assert event[-1] - event[0] == wait + resume
        # Infer from earlier replies alone, irrespective of the bad portion.
        candidates = [i for i in range(18)
                      if (lengths * 2)[18 + i - len(prefix):18 + i] == prefix]
        assert len(candidates) == 1
        i = candidates[0]
        result.append((i + 1, lengths[i], portion))
    return result


def longest(times):
    return max(b - a for a, b in pairwise(times))


def check():
    observed = positions()
    assert [k for k, _, _ in observed] == [3, 2, 11, 5, 1, 8, 6, 2]
    assert [got - want for _, want, got in observed if got > 1] == [1, 1, -1, -1]
    print("Request position, expected length, first Gateway portion", observed)
    assert all(start <= rx < err < tx and abs(tx - new) <= 1
               for start, rx, err, tx, new in EVENTS)
    assert all(a[-1] < b[0] for a, b in pairwise(EVENTS))
    for parts, (start, rx, err, tx, new), (_, expected, first) in zip(
            PORTIONS, EVENTS, observed, strict=True):
        assert parts[0][0] == first and 0 <= rx - start - parts[0][1] <= 11
        assert all(0 < t < new - start for _, t in parts)
        assert all(a < b for (_, a), (_, b) in pairwise(parts))
    assert sum(n == 1 for parts in PORTIONS for n, _ in parts) == 14
    for threshold in (100, 250, 300, 500, 1000):
        sizes = [grouped_size(parts, threshold) for parts in PORTIONS]
        matches = sum(size == expected for size, (_, expected, _) in
                      zip(sizes, observed, strict=True))
        assert matches == 0
        print(f"Silence {threshold} ms: {sizes}, {matches} expected lengths")
    assert longest(BENCH) == 7963 and longest(SERVICE) == 6000
    assert len(DRIVE_HZ) == 15 and sum(hz > 0 for _, hz in DRIVE_HZ) == 9
    assert longest([t for t, _ in DRIVE_HZ]) == 29665
    assert longest([t for t, _ in PRESSURE_BAR]) == 29478
    gaps = []
    for (a, j), (b, k) in pairwise(KUT):
        if b - a < 15000:
            continue
        requests = [new - start for start, _, _, _, new in EVENTS if a < start < new < b]
        assert len(requests) == 2
        assert abs((k - j) * 1000 - (b - a)) < 1000
        assert sum(a < t < b for t in SERVICE) == 5
        gaps.append((b - a, k - j, sum(requests), sum(a < t < b for t in BENCH)))
    assert gaps == [(28567, 28, 21252, 4), (31937, 32, 21343, 5),
                    (29599, 30, 20999, 4), (29406, 30, 21015, 5)]
    print("R2840 gap ms, PLC step, two request intervals ms, bench readings")
    for row in gaps:
        print(*row)
    gap_ms, increments, next_ms, bench_count = map(sum, zip(*gaps))
    assert (gap_ms, increments, next_ms, bench_count) == (119509, 120, 84609, 18)
    assert CLIENT[2] - CLIENT[1] == 33000
    assert CLIENT[1] - CLIENT[0] == 3000
    assert EVENTS[6][1] < CLIENT[1] < EVENTS[7][1] < CLIENT[2]
    assert [t for t, _ in KUT if CLIENT[1] < t < CLIENT[2]] == [200412, 206826]
    print(f"Two request intervals per gap account for {next_ms/gap_ms:.1%} of the total.")
    print("Only one complete Client interruption is visible on the station screenshot.")


if __name__ == "__main__":
    check()

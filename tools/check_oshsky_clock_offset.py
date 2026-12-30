"""Synthetic RTC reads on existing Gateway timing traces. No device I/O."""
import csv
from pathlib import Path

from oshsky_gateway_lab.clock_offset import Probe, estimate


ARCHIVE = (Path(__file__).resolve().parents[1] / "docs" / "reports" / "assets" /
           "oshsky-antenna-50684ff" / "intervals")


def pairs(name):
    with (ARCHIVE / (name + ".csv")).open(encoding="utf-8") as f:
        events = list(csv.DictReader(f))
    # Discard the unpaired events at the boundaries only.
    if events[0]["event"] == "rx":
        events.pop(0)
    if events[-1]["event"] == "tx":
        events.pop()
    times = []
    for tx, rx in zip(events[::2], events[1::2], strict=True):
        if (tx["event"], tx["bytes"], rx["event"]) != ("tx", "8", "rx"):
            raise ValueError("expected adjacent request and response")
        times.append((int(tx["ms"]), int(rx["ms"])))
    return times


def worst_radius(times, preparation_ms=0):
    """Exact worst integer radius for a constant offset and arbitrary splits.

    The lower endpoint L of any intersection is itself a possible offset.
    At fixed L, capturing every stamp at receive maximizes all stamps and
    thus the upper endpoint. At least one lower constraint equals L and
    remains tight. This requires L == -R_i mod 1000 for some receive R_i.
    """
    if not times:
        raise ValueError("empty timing series")
    worst = 0
    for offset in {(-r) % 1000 for _, r in times}:
        rows = [Probe(s, r, (r + offset) // 1000 * 1000, 1, paired=True)
                for s, r in times]
        result = estimate(rows, preparation_ms=preparation_ms, drift_ppm=0)
        if result.lower != offset:
            raise AssertionError("missing tight lower endpoint")
        worst = max(worst, result.radius)
    return worst


def replay(times, size):
    blocks = [times[i:i+size] for i in range(0, len(times)-size+1, size)]
    radii = [worst_radius(block) for block in blocks]
    return (len(radii), max(radii), sum(r > 250 for r in radii),
            max(block[-1][1] - block[0][0] for block in blocks))


if __name__ == "__main__":
    print("archive pairs size blocks worst_ms over_250 max_duration_ms")
    for name in ("control", "history"):
        times = pairs(name)
        for size in (10, 30, 100):
            print(name, len(times), size, *replay(times, size))

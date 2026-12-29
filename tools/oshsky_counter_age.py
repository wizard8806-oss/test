"""Offline comparison of the two PLC counters within one continuous recording.

Read Pump2, Bench, Service, Recovery and optional Link / BenchLink CSVs.
Measure age since the last counter change, not time between TCP events.
A zero tags its whole counter interval, without
assuming that it caused the delay. Run each side of a planned outage separately.
"""
from bisect import bisect_left, bisect_right
from collections import Counter
import csv
from datetime import datetime, timedelta
from itertools import pairwise
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.append(str(Path(__file__).resolve().parent))

from oshsky_link_windows import HEADERS, LIMIT, read
from oshsky_shared_delays import Span, links, overlaps, wall


def ms(t):
    return (t - datetime(2000, 1, 1)) // timedelta(milliseconds=1)


def changes(folder, name):
    index = HEADERS[name].index("PLC") - 1
    previous = None
    for t, row in read(folder, name):
        if not row[index] and name == "Pump2":
            continue  # Other register groups have their own timestamps.
        value = int(row[index])
        if not 0 <= value <= 65535:
            raise ValueError("Invalid counter")
        if previous != value:
            yield ms(t)
            previous = value


def continuous(service):
    """Split on a failed journal read or a gap in the 2-second observations.

    Require a successful journal read on either side of the retained period.
    Do not interpret a radio error alone as a missing local recording.
    """
    start = end = previous = None
    for t, row in service:
        at, status = ms(t), row[0]
        if status not in ("READ", "EMPTY", "UNREADABLE", ""):
            raise ValueError("Invalid journal status")
        if status in ("EMPTY", "UNREADABLE") or (previous is not None and at - previous > 5000):
            if start is not None and end > start:
                yield start, end
            start = end = None
        if status == "READ":
            if start is None:
                start = at
            end = at
        previous = at
    if start is not None and end > start:
        yield start, end


def age_spans(clock, zeros, start, end, limit):
    for a, b in pairwise(clock):
        left, right = max(a + limit, start), min(b, end)
        if left < right:
            tagged = bisect_right(zeros, a) < bisect_left(zeros, b)
            yield Span(left, right, "zero" if tagged else "other")


def good_receives(path):
    """Preserve recording bounds even if no response passes the CRC check."""
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise ValueError("Unexpected link")
    first = last = None
    stamps = []
    for at, event, size, crc in links(path):
        if first is None:
            first = at
        last = at
        if event not in ("Rx", "Tx", "ERR"):
            raise ValueError("Unknown event")
        if event == "Rx" and size and 5 <= size <= 255 and crc == "OK":
            stamps.append(at)
    if first is None:
        raise ValueError("Missing link coverage")
    return first, last, stamps


def recent_in(spans, stream, horizon):
    """Union of intervals where a good frame was seen within the last horizon."""
    first, last, stamps = stream
    active = []
    for span in spans:
        if span.tx - horizon < first or span.end > last:
            raise ValueError("Link coverage does not include the comparison")
        for i in range(bisect_right(stamps, span.tx - horizon), bisect_left(stamps, span.end)):
            start, end = max(span.tx, stamps[i]), min(span.end, stamps[i] + horizon)
            if active and active[-1].end >= start:
                start = active.pop().tx
            active.append(Span(start, end, "recent"))
    return active


def rx_profile(joint_spans, streams, horizon):
    """Exclusive durations, only during simultaneous staleness of both counters."""
    a, b = [recent_in(joint_spans, stream, horizon) for stream in streams]
    both = sum(n for _, _, n in overlaps(a, b))
    total, left, right = [sum(s.end - s.tx for s in spans) for spans in (joint_spans, a, b)]
    return dict(both=both, kut_only=left - both, bench_only=right - both,
                neither=total - left - right + both)


def compare(kut, bench, kut_zeros=(), bench_zeros=(), limit_ms=LIMIT * 1000, *, streams=None):
    """Strictly increasing changed timestamps in ms. No extrapolation at edges."""
    if (limit_ms < 0 or min(len(kut), len(bench)) < 2 or
            any(a >= b for seq in (kut, bench) for a, b in pairwise(seq)) or
            any(a > b for seq in (kut_zeros, bench_zeros) for a, b in pairwise(seq))):
        raise ValueError("Invalid or insufficient readings")
    start, end = max(kut[0], bench[0]), min(kut[-1], bench[-1])
    if start >= end:
        raise ValueError("No common coverage")
    left = list(age_spans(kut, kut_zeros, start, end, limit_ms))
    right = list(age_spans(bench, bench_zeros, start, end, limit_ms))
    joint = list(overlaps(left, right))
    both = sum(n for _, _, n in joint)
    result = dict(window_ms=end - start, both_ms=both)
    for i, (name, spans) in enumerate((("kut", left), ("bench", right))):
        linked = {pair[i] for pair in joint if pair[2] >= 1000}
        marked = sum(s.end - s.tx for s in spans if s.kind == "zero")
        result[name + "_spans"] = len(spans)
        result[name + "_joint_ge_1s"] = len(linked)
        result[name + "_only_ms"] = sum(s.end - s.tx for s in spans) - both
        result[name + "_only_in_zero_intervals_ms"] = marked - sum(
            pair[2] for pair in joint if pair[i].kind == "zero")
    result["fresh_both_ms"] = end - start - both - result["kut_only_ms"] - result["bench_only_ms"]
    if streams is not None:
        spans = [Span(max(a.tx, b.tx), min(a.end, b.end), "joint") for a, b, _ in joint]
        for secs in (5, 10):
            for state, duration in rx_profile(spans, streams, secs * 1000).items():
                result[f"joint_rx_{secs}s_{state}_ms"] = duration
    return result


def summarize(folder):
    epochs = list(continuous(read(folder, "Service")))
    clocks = [list(changes(folder, name)) for name in ("Pump2", "Bench")]
    zeros = {"kut": [], "bench": []}
    for t, (side, event, *_) in read(folder, "Recovery"):
        if side not in zeros:
            raise ValueError("Unknown station")
        if event == "single_zero":
            zeros[side].append(ms(t))
    paths = [folder / name for name in ("Link.csv", "BenchLink.csv")]
    streams = [good_receives(p) for p in paths] if any(p.exists() for p in paths) else None
    totals = Counter()
    windows = []
    for begin, end in epochs:
        a, b = [c[bisect_left(c, begin):bisect_right(c, end)] for c in clocks]
        if min(len(a), len(b)) < 2 or max(a[0], b[0]) >= min(a[-1], b[-1]):
            continue
        totals.update(compare(a, b, zeros["kut"], zeros["bench"], streams=streams))
        windows.append((wall(max(a[0], b[0])), wall(min(a[-1], b[-1]))))
    if not windows:
        raise ValueError("No comparable data")
    return dict(limit_s=LIMIT, windows=windows, totals=totals)


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        raise SystemExit("python -IB oshsky_counter_age.py BEFORE_DIR [AFTER_DIR]")
    try:
        print(json.dumps([summarize(Path(name)) for name in sys.argv[1:]], indent=2))
    except (OSError, ValueError, csv.Error) as error:
        raise SystemExit("Incomplete or invalid capture: " + type(error).__name__)

"""Compare two saved MasterOPC event streams with sampled loopback states.

Only the three reduced CSV files from the observers. No service, port or device
access. A Tx-to-Tx span includes retries and client downtime. It never measures
a modem RTT. An overlap counts a pair of intervals, not a causal incident.
"""
from bisect import bisect_left
from collections import Counter
import csv
from datetime import datetime, timedelta
import json
from pathlib import Path
from statistics import median
import sys
from typing import NamedTuple


class Span(NamedTuple):
    tx: int
    end: int
    kind: str


def attempts(rows):
    """Only completed attempts. Give a single byte its own category."""
    result = []
    tx = last = None
    received = []
    error = False
    for ms, event, size, crc in rows:
        if last is not None and ms < last:
            raise ValueError("clock reversal")
        last = ms
        if event == "ERR":
            error = True
        elif event == "Rx":
            if len(received) < 2:  # No need to retain a long run of unmatched input.
                received.append((ms, size, crc))
        elif event == "Tx":
            good = size == 8 and crc == "OK"
            if good and tx is not None and ms > tx:
                if not received and error and ms - tx >= 5000:
                    result.append(Span(tx, ms, "silent"))
                elif len(received) == 1:
                    at, length, check = received[0]
                    if length == 1:
                        result.append(Span(tx, ms, "single"))
                    elif not error and check == "OK" and length and 5 <= length <= 255:
                        if at - tx >= 1000:
                            result.append(Span(tx, at, "slow"))
                        if ms - at >= 5000:
                            result.append(Span(at, ms, "idle"))
            tx, received, error = ms if good else None, [], False
        else:
            raise ValueError("unknown event")
    return result


def overlaps(left, right):
    """Both inputs are non-overlapping half-open spans in chronological order."""
    i = j = 0
    while i < len(left) and j < len(right):
        a, b = left[i], right[j]
        duration = min(a.end, b.end) - max(a.tx, b.tx)
        if duration > 0:
            yield a, b, duration
        if a.end <= b.end:
            i += 1
        if b.end <= a.end:
            j += 1


def rows(path, header):
    # Snapshot the length once, drop an unfinished tail and never print raw data.
    with path.open("rb") as f:
        length = f.seek(0, 2)
        if length > 64 * 1024 * 1024:
            raise ValueError("unexpected file size")
        f.seek(0)
        data = f.read(length)
    lines = data[:data.rfind(b"\n") + 1].decode("utf-8-sig").splitlines()
    reader = csv.reader(lines, delimiter=";", strict=True)
    names = next(reader, [])
    if names != header:
        raise ValueError("unexpected layout")
    previous = None
    for row in reader:
        if len(row) != len(header):
            raise ValueError("short row")
        at = datetime.fromisoformat(row[0])
        if at.tzinfo or (previous and at < previous):
            raise ValueError("unsupported clock")
        previous = at
        yield (at - datetime(2000, 1, 1)) // timedelta(milliseconds=1), row


def links(path):
    for ms, (_, kind, size, check) in rows(path, ["Время ПК", "Событие", "Байт", "CRC"]):
        yield ms, kind, int(size) if size else None, check


def bounds(span, stamps, states):
    """Last confirmed pair, first absent, last absent, first pair after.

    Require a contiguous view of the entire span. Never bridge a hole, an
    owner change, multiple transitions or a second disappearance.
    """
    begin = bisect_left(stamps, span.tx) - 1
    end = bisect_left(stamps, span.end)
    if begin < 0 or end >= len(stamps):
        return None
    sub = states[begin:end + 1]
    if sub[0] != 'PAIR' or sub[-1] != 'PAIR' or 'NONE' not in sub:
        return None
    if any(not 0 < stamps[i+1] - stamps[i] <= 1500 for i in range(begin, end)):
        return None
    lo = sub.index('NONE')
    hi = len(sub) - 1 - sub[::-1].index('NONE')
    if sub != ['PAIR'] * lo + ['NONE'] * (hi-lo+1) + ['PAIR'] * (len(sub)-1-hi):
        return None
    return tuple(stamps[begin+i] - span.tx for i in (lo-1, lo, hi, hi+1))


def metrics(values):
    return [len(values), min(values), median(values), max(values)] if values else [0]


def wall(ms):
    return (datetime(2000, 1, 1) + timedelta(milliseconds=ms)).isoformat(" ", timespec="milliseconds")


def summarize(day, paired):
    header = ["wall_ms", "read_ms"] + [
        name + "_" + field for name in ("kut", "bench")
        for field in ("state", "client", "gateway", "tw", "generation")]
    pair_rows = rows(paired / "Pairs.csv", header)
    stamps, sides = [], [[], []]
    for at, row in pair_rows:
        stamps.append(at)
        for dest, state in zip(sides, (row[2], row[7])):
            if state not in ("PAIR", "NONE", "TRANSITION", "MULTIPLE", "OWNER_CHANGED"):
                raise ValueError("unexpected pair state")
            dest.append(state if 0 <= int(row[1]) <= 100 else "UNCERTAIN")
    if not stamps:
        raise ValueError("no pair observations")
    windows = []
    for name in ("Link.csv", "BenchLink.csv"):
        events = list(links(day / name))
        if not events:
            raise ValueError("missing branch")
        windows.append((events[0][0], events[-1][0], attempts(events)))
    start = max(stamps[0], *(w[0] for w in windows))
    end = min(stamps[-1], *(w[1] for w in windows))
    if start >= end:
        raise ValueError("no common coverage")
    out = {"from": wall(start), "to": wall(end)}
    both = []
    for name, (_, _, spans), states in zip(("kut", "bench"), windows, sides):
        selected = [s for s in spans if start <= s.tx and s.end <= end]
        both.append(selected)
        silent = [s for s in selected if s.kind == "silent"]
        seen = [b for s in silent if (b := bounds(s, stamps, states)) is not None]
        out[name] = {
            "counts": dict(Counter(s.kind for s in selected)),
            "silent_tx_to_tx_ms": metrics([s.end-s.tx for s in silent]),
            "last_pair_ms": metrics([b[0] for b in seen]),
            "first_absent_ms": metrics([b[1] for b in seen]),
            "last_absent_ms": metrics([b[2] for b in seen]),
            "restored_ms": metrics([b[3] for b in seen]),
        }
    long = [(a,b,n) for a,b,n in overlaps(*both) if n >= 1000]
    out["overlap_ge_1s"] = dict(Counter(a.kind + "/" + b.kind for a,b,n in long))
    same = [(a,b,n) for a,b,n in long if a.kind == b.kind == "silent"]
    out["silent_overlap_ms"] = metrics([n for _,_,n in same])
    out["latest_joint"] = [[wall(a.tx), b.tx-a.tx, n] for a,b,n in same[-5:]]
    return out


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("python -IB oshsky_shared_delays.py DIRECTORY_WITH_LINKS DIRECTORY_WITH_PAIRS")
    try:
        print(json.dumps(summarize(Path(sys.argv[1]), Path(sys.argv[2]))))
    except (OSError, ValueError, IndexError, csv.Error) as exc:
        raise SystemExit("Incomplete or unsupported input: " + type(exc).__name__)

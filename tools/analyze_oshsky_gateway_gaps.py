"""Offline timing of one Oshsky Main window from a reduced Gateway CSV.

ms,event,bytes = elapsed integer milliseconds, tx/rx/break, frame length
(empty when unknown). Use log order. Insert break at every session change,
timeout, missing section or ambiguous exchange. Never include frame contents.
Lengths locate a recurring observation point, not an address or a fault cause.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from statistics import median
from typing import NamedTuple


# RTU sizes for the archived base profile. A length is never a CRC or a tag value.
PROFILE = (13, 57, 45, 57, 9, 23, 7, 7, 33, 15, 7, 57, 39, 9, 17, 41, 25, 45)


class Event(NamedTuple):
    ms: int
    kind: str
    size: int | None


def events(stream):
    rows = csv.reader(stream, strict=True)
    if next(rows, None) != ["ms", "event", "bytes"]:
        raise ValueError("Expected ms,event,bytes")
    previous = 0
    for number, row in enumerate(rows, 2):
        try:
            time, kind, length = row
            ms = int(time)
            size = int(length) if length else None
        except ValueError:
            raise ValueError(f"Malformed event at row {number}") from None
        if ms < previous or kind not in ("tx", "rx", "break"):
            raise ValueError(f"Invalid clock or event at row {number}")
        if size is not None and (size <= 0 or kind == "break"):
            raise ValueError(f"Invalid size at row {number}")
        yield Event(ms, kind, size)
        previous = ms


def stats(intervals):
    if not intervals:
        return {"n": 0}
    values = sorted(end.ms - start.ms for start, end in intervals)
    longest = max(intervals, key=lambda pair: pair[1].ms - pair[0].ms)
    return {
        "n": len(values), "median_ms": median(values),
        "p95_ms": values[95 * (len(values) - 1) // 100],
        "max_ms": values[-1], "max_start_ms": longest[0].ms,
        "sum_ms": sum(values), "ge_1000_ms": sum(v >= 1000 for v in values),
        "ge_5000_ms": sum(v >= 5000 for v in values),
    }


def periods(segment):
    """From one 45-byte reply to the next at the same observed position."""
    marks = [i for i in range(2, len(segment) - 2)
             if segment[i].kind == "rx"
             and [e.size for e in segment[i-2:i+3]] == [25, 8, 45, 8, 13]]
    for first, last in zip(marks, marks[1:]):
        # Restrict the phase split to complete 18-block patterns compatible
        # with the current profile. Leave other adjacent timings in totals.
        if last - first != 36:
            continue
        block = segment[first:last+1]
        if any(e.size != 8 for e in block[1::2]) or any(
                e.size not in range(7, 62, 2) for e in block[::2]):
            continue
        yield block


def cadence(segments):
    """Observed reply spacings only. Changing a schedule also changes timings."""
    by_step = [[] for _ in range(18)]
    by_position = [[] for _ in range(18)]
    matches = 0
    for segment in segments:
        replies = [e for e in segment if e.kind == "rx"]
        for step, pairs in enumerate(by_step, 1):
            pairs.extend(zip(replies, replies[step:]))

        previous = None
        for block in periods(segment):
            # A shared endpoint and identical length sequences are required.
            # Two 45-byte replies occur in this profile, so size alone is
            # not a unique reference. Do not bridge a rejected partial scan.
            current = block[2::2]
            if (previous is not None and previous[-1] is block[0]
                    and all(a.size == b.size for a, b in zip(previous, current))):
                matches += 1
                for pairs, a, b in zip(by_position, previous, current):
                    pairs.append((a, b))
            previous = current

    def summary(pairs):
        if not pairs:
            return {"n": 0}
        durations = [b.ms - a.ms for a, b in pairs]
        start, end = pairs[durations.index(max(durations))]
        return {"n": len(pairs), "max_ms": end.ms - start.ms,
                "max_start_ms": start.ms, "max_end_ms": end.ms,
                "over_10000_ms": sum(t > 10000 for t in durations),
                "ge_15000_ms": sum(t >= 15000 for t in durations)}

    return {
        "adjacent_matching_periods": matches,
        "same_position": [dict(position=i, **summary(pairs))
                          for i, pairs in enumerate(by_position, 1)],
        "sliding_rx_spans": [dict(steps=i, **summary(pairs))
                             for i, pairs in enumerate(by_step, 1)],
    }


def interruptions(rows):
    """Describe timing in one pre-separated flow, keeping split reads as separate events."""
    pauses, long_gaps = [], []
    singles = intervals = 0
    previous = []
    rx = []
    tx = mark = None
    for event in rows:
        if event.kind == "break":
            previous.clear()
            rx.clear()
            tx = mark = None
            continue
        if event.kind == "rx":
            if tx is not None:
                rx.append(event)
            if event.size == 1:
                singles += 1
            if event.size == 39:
                if mark is not None:
                    intervals += 1
                    if event.ms - mark >= 15000:
                        long_gaps.append({"start_ms": mark, "end_ms": event.ms, "gap_ms": event.ms - mark})
                mark = event.ms
            continue
        if tx is not None:
            if event.ms - tx.ms >= 5000:
                position = None
                if tx.size == 8 and len(previous) == len(PROFILE):
                    for i in range(len(PROFILE)):
                        if tuple(previous) == PROFILE[i:] + PROFILE[:i]:
                            position = i + 1
                            break
                pauses.append({
                    "start_ms": tx.ms, "gap_ms": event.ms - tx.ms,
                    "candidate_position": position,
                    "expected_bytes": PROFILE[position - 1] if position else None,
                    "receives": [{"after_ms": e.ms - tx.ms, "bytes": e.size} for e in rx],
                })
            if tx.size == 8 and len(rx) == 1 and rx[0].size in PROFILE:
                previous.append(rx[0].size)
                previous = previous[-len(PROFILE):]
            else:
                previous.clear()
        tx = event
        rx.clear()
    return {"single_bytes": singles, "pauses_ge_5s": pauses,
            "rx39_intervals": intervals, "rx39_gaps_ge_15s": long_gaps}


def analyze(stream, *, include_cadence=False, include_interruptions=False):
    segments = []
    segment = []
    breaks = repeats = 0
    rows = list(events(stream)) if include_interruptions else events(stream)
    for event in rows:
        if event.kind == "break":
            breaks += 1
            segment = []
            continue
        if segment and segment[-1].kind == event.kind:
            repeats += 1
            segment = []
        if not segment:
            segments.append(segment)
        segment.append(event)
    if not segments:
        raise ValueError("No Main events")

    responses, waits, marked, other, spans, detail = [], [], [], [], [], []
    for segment in segments:
        for a, b in zip(segment, segment[1:]):
            (responses if a.kind == "tx" else waits).append((a, b))
        for block in periods(segment):
            spans.append((block[0], block[-1]))
            marked.append((block[0], block[1]))
            other.extend(zip(block[2::2], block[3::2]))
            elapsed = block[-1].ms - block[0].ms
            response = sum(b.ms - a.ms for a, b in zip(block[1::2], block[2::2]))
            gap = block[1].ms - block[0].ms
            detail.append({"start_ms": block[0].ms, "elapsed_ms": elapsed,
                           "responses_ms": response, "after_45_ms": gap,
                           "other_waits_ms": elapsed - response - gap})
    result = {
        "breaks": breaks, "repeated_directions": repeats,
        "tx_to_rx": stats(responses), "rx_to_tx": stats(waits),
        "period_18": stats(spans), "after_45_in_period": stats(marked),
        "other_17_in_period": stats(other),
        "waits_outside_periods": len(waits) - len(marked) - len(other),
        "periods": detail,
    }
    if include_cadence:
        result["cadence"] = cadence(segments)
    if include_interruptions:
        result["interruptions"] = interruptions(rows)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--cadence", action="store_true",
                        help="Compare matching positions and spans of 1–18 reply steps")
    parser.add_argument("--interruptions", action="store_true",
                        help="Show TX pauses and 39-byte reply intervals for one base-profile flow")
    args = parser.parse_args()
    try:
        with args.csv.open(encoding="utf-8-sig", newline="") as stream:
            print(json.dumps(analyze(stream, include_cadence=args.cadence,
                                     include_interruptions=args.interruptions), indent=2))
    except (ValueError, csv.Error, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()

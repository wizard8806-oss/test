"""Compare visible TEST_ONLY samples with source time for a single run.

Use simultaneous views of the live status only. A historical cursor is not
a live sample. Relative lag cannot detect both clients freezing together.
"""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path

from audit_oshsky_phone_queue import records


FIELDS = ["frame", "run_id", "operator_seq", "viewer_seq", "viewer_age_s", "state"]
STALE_MS = 15_000


def audit(source, frames):
    with Path(frames).open(encoding="utf-8-sig", newline="") as file:
        reader = csv.reader(file, strict=True)
        if next(reader, None) != FIELDS:
            raise ValueError(f"Expected {','.join(FIELDS)}")
        rows = list(reader)
    if not rows or any(len(row) != len(FIELDS) for row in rows):
        raise ValueError("Missing or incomplete frame records")
    run = int(rows[0][1])
    samples = records(source, run, 0, 2**63 - 1)
    if run < 1 or not samples or any(len(entry) != 1 for entry in samples.values()):
        raise ValueError("Expected one non-empty source run with unique samples")
    times = {seq: samples[seq][0][0] for seq in sorted(samples)}
    if list(times.values()) != sorted(times.values()):
        raise ValueError("Source clock moved backwards, inspect the time series")

    counts = Counter()
    seen = set()
    violations = []
    max_lag = None
    for frame, run_id, operator, viewer, age, state in rows:
        if not frame.strip() or frame in seen or int(run_id) != run:
            raise ValueError("Expected unique frame labels from the same run")
        seen.add(frame)
        counts[state] += 1
        if state in ("hidden", "unreadable"):
            if viewer or age or (operator and int(operator) not in times):
                raise ValueError(f"{frame}: check the hidden or unreadable row")
            continue
        if state != "current" or not age.isascii() or not age.isdecimal():
            raise ValueError(f"{frame}: expected current with age in whole seconds")
        a, b = int(operator), int(viewer)
        if a not in times or b not in times:
            raise ValueError(f"{frame}: sample not found in source")
        lag = times[a] - times[b]
        max_lag = lag if max_lag is None else max(max_lag, lag)
        if lag >= STALE_MS or int(age) * 1000 >= STALE_MS:
            violations.append(dict(frame=frame, operator_seq=a, viewer_seq=b,
                                   lag_ms=lag, shown_age_s=int(age)))
    return dict(run_id=run, frames=len(rows), current=counts["current"],
                hidden=counts["hidden"], unreadable=counts["unreadable"],
                max_operator_minus_viewer_ms=max_lag, violations=violations)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("frames", type=Path)
    args = parser.parse_args()
    try:
        report = audit(args.source, args.frames)
    except (ValueError, OSError, csv.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))
    if report["violations"]:
        return 1
    if not report["current"] or report["unreadable"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

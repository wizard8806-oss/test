"""Measure gaps between recorded frames and readable pairs in one TEST_ONLY desktop-web.csv."""
import argparse
from collections import Counter
import csv
from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path


FIELDS = "frame,msk,mono_s,grab_ms,operator_seq,viewer_seq,viewer_age_s,state".split(",")


def coverage(path):
    """A pair needs two readable counters in the same frame of a single run."""
    frames, pairs = [], []
    states = Counter()
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        if reader.fieldnames != FIELDS:
            raise ValueError(f"Expected {','.join(FIELDS)}")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"Malformed record on line {reader.line_num}")
            state = row["state"]
            number = int(row["frame"])
            t = Decimal(row["mono_s"])
            datetime.fromisoformat(row["msk"])
            if not t.is_finite() or t < 0 or number < 0 or (
                    frames and (t <= frames[-1][0] or number <= frames[-1][1])):
                raise ValueError(f"Invalid frame order on line {reader.line_num}")
            a, b, age = row["operator_seq"], row["viewer_seq"], row["viewer_age_s"]
            if any(x and not (x.isascii() and x.isdigit()) for x in (a, b, age)):
                raise ValueError(f"Invalid counter or age in frame {number}")
            frames.append((t, number))
            if state == "current" and a and b and age:
                pairs.append(frames[-1])
            elif state not in ("hidden", "unreadable") or b or age:
                raise ValueError(f"Ambiguous viewer state in frame {number}")
            states[state] += 1
    if not frames:
        raise ValueError("No recorded frames")

    def gap(left, right):
        return {"from_frame": left[1], "to_frame": right[1], "seconds": float(right[0] - left[0])}

    def intervals(points):
        steps = [gap(a, b) for a, b in zip(points, points[1:])]
        return {"max_s": max((s["seconds"] for s in steps), default=None),
                "at_least_15s": [s for s in steps if s["seconds"] >= 15]}

    return {
        "frames": len(frames), "duration_s": float(frames[-1][0] - frames[0][0]),
        "paired": len(pairs), "hidden": states["hidden"], "unreadable": states["unreadable"],
        "capture_intervals": intervals(frames), "pair_intervals": intervals(pairs),
        "before_first_pair": gap(frames[0], pairs[0]) if pairs else None,
        "after_last_pair": gap(pairs[-1], frames[-1]) if pairs else None,
        "no_pairs": not pairs,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    try:
        print(json.dumps(coverage(parser.parse_args().capture), indent=2))
    except (OSError, ValueError, csv.Error, InvalidOperation) as exc:
        parser.error(str(exc))

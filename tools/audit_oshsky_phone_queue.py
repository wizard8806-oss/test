"""Compare one LAB_A run with the adapter input log and a four-drive SQL export."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path


def records(path, run, first, last, *, sql=False):
    header = ["run_id", "seq", "observed_ms"] + (["drive"] if sql else [])
    entries = defaultdict(list)
    with Path(path).open(encoding="utf-8-sig", newline="") as file:
        rows = csv.reader(file)
        if next(rows, []) != header:
            raise ValueError(f"{path}: expected {','.join(header)}")
        for number, row in enumerate(rows, start=2):
            if len(row) != len(header) or not all(s.isascii() and s.isdigit() for s in row):
                raise ValueError(f"{path}:{number}: expected integers")
            run_id, seq, stamp, *drive = map(int, row)
            if run_id != run or not first <= seq <= last or len(str(stamp)) != 13:
                raise ValueError(f"{path}:{number}: wrong run, sequence range or UTC timestamp")
            entries[seq].append((stamp, *drive))
    return entries


def compare(source, received, database, run, first, last):
    if run < 1 or not 0 <= first <= last or last - first >= 1_000_000:
        raise ValueError("Expected one positive lab run with 1 to 1000000 sequential samples")
    original = records(source, run, first, last)
    accepted = records(received, run, first, last)
    rows = records(database, run, first, last, sql=True)
    issues = defaultdict(list)
    for seq in range(first, last + 1):
        sample = original.get(seq, [])
        inbox = accepted.get(seq, [])
        archive = rows.get(seq, [])
        if len(sample) != 1:
            issues["duplicate_source" if sample else "missing_source"].append(seq)
        if sample and not inbox:
            issues["missing_at_adapter"].append(seq)
        if inbox and not sample:
            issues["adapter_without_source"].append(seq)
        if inbox and not archive:
            issues["missing_in_sql"].append(seq)
        if archive and not inbox:
            issues["sql_without_adapter"].append(seq)
        if archive and Counter(row[1] for row in archive) != Counter([1, 2, 3, 4]):
            issues["wrong_drives"].append(seq)
        if len({row[0] for row in sample + inbox + archive}) > 1:
            issues["time_mismatch"].append(seq)
    return dict(run_id=run, expected=last - first + 1, source=len(original), received=len(accepted),
                redeliveries=sum(len(inbox)-1 for inbox in accepted.values()), archived=len(rows),
                sql_rows=sum(map(len, rows.values())), issues=dict(issues), ok=not issues)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "received", "database"):
        parser.add_argument(name, type=Path)
    for name in ("run", "first", "last"):
        parser.add_argument("--" + name, type=int, required=True)
    try:
        result = compare(**vars(parser.parse_args()))
    except (ValueError, OSError, csv.Error) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

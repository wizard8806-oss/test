"""Verify the compact three-way transfer of the TEST_ONLY run on 21 December."""
import csv
from collections import Counter
from hashlib import sha256
from pathlib import Path

from audit_oshsky_phone_queue import compare

ROOT = Path(__file__).resolve().parents[1] / "docs/reports/phone21-memory"
DIGEST = "b7db21801f204ebf1348616397baec9c802b96910e581f4de4b6eb7498b2cbaa"
RUN = 20261221103246


def main():
    files = [ROOT / f"run-{name}.csv" for name in ("source", "received", "database")]
    result = compare(*files, RUN, 1, 3148)
    if not result["ok"] or result["redeliveries"] or result["sql_rows"] != 12592:
        raise ValueError(result)
    for file in files:
        with file.open(encoding="ascii") as stream:
            rows = list(csv.DictReader(stream))
        stamps = {int(r["seq"]): r["observed_ms"] for r in rows}
        ordered = [stamps[n] for n in range(1, 3149)]
        if sha256(",".join(ordered).encode("ascii")).hexdigest() != DIGEST:
            raise ValueError(file.name)
        print(file.name, len(rows), "digest OK")
    gaps = Counter(int(b)-int(a) for a, b in zip(ordered, ordered[1:]))
    print("intervals in ms", sorted(gaps.items()))


if __name__ == "__main__":
    main()

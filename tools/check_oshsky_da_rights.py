"""Compare a saved per-item OPC DA export with the reviewed Oshsky ItemIDs.

Input: UTF-8 CSV item,access_rights,hresult from ONE native DA observation.
Only OPC_READABLE (1) and S_OK (0) qualify. No COM, device or network access.
"""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import re

from audit_oshsky_r1m import BINDINGS, BINDINGS_SHA


def expected_items():
    data = BINDINGS.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != BINDINGS_SHA:
        raise ValueError("Unreviewed station map")
    names = [r["item"] for r in csv.DictReader(io.StringIO(data.decode("utf-8-sig")))]
    if len(names) != 117 or len(set(names)) != 117:
        raise ValueError("Expected exactly 117 distinct ItemIDs")
    return names


def inspect_export(raw):
    expected = set(expected_items())
    rows = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    if next(rows, None) != ["item", "access_rights", "hresult"]:
        raise ValueError("Expected item,access_rights,hresult")
    seen, errors, wrong = set(), [], []
    for line, row in enumerate(rows, 2):
        if len(row) != 3 or row[0] not in expected or row[0] in seen:
            raise ValueError(f"Invalid, duplicate or unexpected row {line}")
        item, access, hr = row
        seen.add(item)
        if not re.fullmatch(r"0|0[xX]0{1,8}", hr):
            errors.append(item)
        if not re.fullmatch(r"1|0[xX]0{0,7}1", access):
            wrong.append(item)
    return dict(sha256=hashlib.sha256(raw).hexdigest(), rows=len(seen),
                missing=sorted(expected - seen), notReadOnly=wrong, notSOK=errors,
                all117ReadOnly=seen == expected and not wrong and not errors)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("csv", type=Path, help="One saved DA observation, no values or secrets")
    args = p.parse_args()
    try:
        result = inspect_export(args.csv.read_bytes())
    except (ValueError, OSError, csv.Error):
        p.error("Cannot verify DA export. Check file, header, encoding, IDs and map.")
    print(json.dumps({"scope": "saved DA rights only", **result}, indent=2))
    return 0 if result["all117ReadOnly"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

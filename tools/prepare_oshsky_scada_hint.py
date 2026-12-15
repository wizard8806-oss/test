"""Shorten one setpoint hint in a new, offline copy of the r1n review scripts."""
import argparse
import hashlib
from pathlib import Path

from patch_oshsky_scada_radio_reader import pack, parse_scripts

REVIEW = "f0df17c5aa04766c61dcd9393634a114a042560d1bbb36899d8f4aa893292837"
OLD = "Выберите новую уставку кнопками «-» и «+», затем «Применить». Данные: "
HINT = "Задайте уставку кнопками «-» и «+» и нажмите «Применить». "


def change_hint(source, expected_count):
    before = parse_scripts(source)
    rows = [row for row in before if row[1] == "StationDiagnostics"]
    if len(before) != expected_count or len(rows) != 1:
        raise ValueError("Unexpected script inventory")
    row = rows[0]
    lines = row[3]
    hit = [i for i, line in enumerate(lines)
           if line.strip() == f"ProcessMainScope.Text := '{OLD}' + Reason"]
    if len(hit) != 1 or source.count(OLD.encode("utf-16-le")) != 1:
        raise ValueError("Expected one original hint")
    i = hit[0]
    if (i == 0 or i+1 >= len(lines) or lines[i-1].strip() != "if SpControlText = '' then"
            or lines[i+1].strip() != "else ProcessMainScope.Text := SpControlText;"):
        raise ValueError("Unexpected setpoint status handling")
    new = lines.copy()
    new[i] = lines[i].replace(OLD, HINT)
    body = pack(lines)
    if source.count(body) != 1:
        raise ValueError("Expected a unique native script body")
    result = source.replace(body, pack(new))
    expected = before.copy()
    expected[before.index(row)] = (*row[:3], new)
    if parse_scripts(result) != expected or result.replace(pack(new), body) != source:
        raise ValueError("Other scripts, metadata or native bytes changed")
    return result


def prepare(source):
    if hashlib.sha256(source).hexdigest() != REVIEW:
        raise ValueError("Expected the offline r1n counter review, not clean or TEST_RO")
    return change_hint(source, 107)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.suffix.lower() != ".ssc" or args.out.is_symlink():
        parser.error("Use a new .ssc staging file")
    data = prepare(args.review.read_bytes())
    with args.out.open("xb") as stream:
        stream.write(data)
    if args.out.read_bytes() != data:
        raise ValueError("Saved script file differs")
    print(hashlib.sha256(data).hexdigest())

"""Build the offline viewer for the verified Queue20 guest run."""
import argparse
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = "20261220214935"


def build(receipts, output):
    data = []
    with (ROOT / "docs/reports/oshsky-queue-vm/database.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))[1:]
    if len(rows) != 2602 * 4:
        raise ValueError("unexpected database length")
    for seq in range(1, 2603):
        key = f"{RUN}_{seq}"
        frame = (receipts / f"oshq_{key}.txt").read_text("ascii").strip().split("|")
        if len(frame) != 14 or frame[:2] != ["Q1", key] or frame[-1] != "END"+key:
            raise ValueError(key)
        for drive in range(1, 5):
            if rows[4*(seq-1)+drive-1] != [RUN, str(seq), frame[2], str(drive)]:
                raise ValueError("SQL key mismatch at "+key)
        data.append([int(frame[2])//1000] + [None if s == "-" else int(s)/1000 for s in frame[3:-1]])
    if any(data[n-1][0]-data[n-2][0] != gap for n, gap in [(1546,14),(1785,10)]):
        raise ValueError("unexpected intervals")
    if [data[i-1][9] for i in (914,915,929,930,931,932)] != [35,None,None,0,0,35]:
        raise ValueError("drive 4")
    if data[2136][2] != 4.2 or data[931][1] is not None or data[914][7] != 0:
        raise ValueError("setpoint, pressure or drive 3")
    ui = ROOT / "ui/station-comparison"
    template = (ui/"record.template.html").read_text("utf8")
    css = (ui/"phone.css").read_text("utf8").split("svg{")[0]
    with output.open("x", encoding="utf8") as f:
        f.write(template.replace("/*BASE*/", css).replace("/*ROWS*/",json.dumps(data,separators=(",",":"))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("receipts", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.receipts, args.output)

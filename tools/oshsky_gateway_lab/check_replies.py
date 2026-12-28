"""Check synthetic client logs or the archived table, without opening sockets."""
from argparse import ArgumentParser
import csv
from itertools import product
from pathlib import Path
import re
import sys

TABLE = Path(__file__).resolve().parents[2] / "docs/reports/oshsky-late-masteropc-20261228.csv"
PAIRS = {"one": (1, 1), "four": (4, 4), "cross": (1, 4), "counter": (17, 17), "adjacent": (1, 1)}
CASES = "control both only near delayed joined badcrc".split()
COLS = "profile case words_before words_after recovered_tx_ms first_ms fresh_ms controls".split()


def require(ok):
    if not ok:
        raise ValueError("Unexpected scenario or incomplete evidence")


def extract(directory):
    for profile, case in product(PAIRS, CASES):
        log = (directory / f"{profile}-{case}" / "log").read_text(encoding="utf-8")
        require(log.count("Client already connected, close old connection and accept new") == 1)
        require(f"READY rehearse {profile} {case}\n" in log)
        start, = re.findall(r"^TX ([.0-9]+) delay=.* partial bytes=1$", log, re.M)
        retry, = re.findall(r"^RX ([.0-9]+) R\d+/\d+\nRETRY ", log, re.M)
        old, new, late, fresh, controls = re.findall(
            rf"^STREAM case={case} words=(\d+)/(\d+) late_ms=([-0-9.]+) fresh_ms=([-0-9.]+) checks=(\d+)$",
            log, re.M)[0]
        require(log.count("STREAM case=") == 1)
        yield [profile, case, old, new, f"{float(retry)-float(start):.3f}",
               "" if late == "-1.000" else late, "" if fresh == "-1.000" else fresh, controls]


def check(rows):
    require(len(rows) == len(PAIRS) * len(CASES))
    for (p, c), row in zip(product(PAIRS, CASES), rows, strict=True):
        profile, case, a, b, retry, late, fresh, controls = row
        require((p, c) == (profile, case) and (int(a), int(b)) == PAIRS[p])
        require(controls == "2" and 9900 <= float(retry) < 11000)
        require((late == "") == (case == "control") and (fresh == "") == (case == "only"))
        if late and fresh:
            require((float(fresh) - float(late) < 100) == (case in ("near", "joined")))
        for x in (late, fresh):
            if x:
                require(0.0 < float(x) < 1000.0)
        if late and fresh:
            require(float(late) <= float(fresh))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--from-logs", type=Path, help="Write a checked CSV to stdout")
    args = parser.parse_args()
    if args.from_logs:
        rows = list(extract(args.from_logs))
        check(rows)
        csv.writer(sys.stdout, lineterminator="\n").writerows([COLS, *rows])
    else:
        with TABLE.open(encoding="utf-8", newline="") as file:
            header, *rows = csv.reader(file)
        require(header == COLS)
        check(rows)
        print(len(rows), "verified streams with", sum(int(row[-1]) for row in rows), "controls")

"""Summarise two branches of an existing MasterOPC log, without connecting to either.

Use local Windows times. An empty branch is a normal result. Each read is
parsed separately, so a partial response never pairs with a different file.
"""
import argparse
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import time

from oshsky_night_log import FORMAT, LIMIT, replies, shared_tail

NAMES = {b"codex": "kut", "Стенд".encode(): "bench", "Стенд".encode("cp1251"): "bench"}
BRANCH = re.compile(rb"^\[(.{23})\]\s+\w+\s*:\s*(" + b"|".join(NAMES) + rb")(?=[:.])")
DEVICE = re.compile(rb"^(?:::?|\.)Device1:")


def tail(path):
    if os.name == "nt":
        return shared_tail(path)
    with path.open("rb") as src:
        offset = max(0, src.seek(0, 2) - LIMIT)
        src.seek(offset)
        value = src.read(LIMIT)
        return value.partition(b"\n")[2] if offset else value


def split(snapshot, start, end):
    if snapshot.count(b"\0") > len(snapshot) // 6:
        pos = snapshot.find(b"[\0")
        snapshot = snapshot[pos:].decode("utf-16le", "replace").encode() if pos >= 0 else b""
    for row in snapshot.removeprefix(b"\xef\xbb\xbf").splitlines(keepends=True):
        match = BRANCH.match(row)
        if not match or not row.endswith(b"\n"):
            continue
        try:
            stamp = datetime.strptime(match[1].decode("ascii"), FORMAT)
        except ValueError:
            continue
        if not start <= stamp <= end:
            continue
        suffix = row[match.end():]
        # Normalise only the exact station and device tokens for the shared parser.
        if DEVICE.match(suffix):
            suffix = DEVICE.sub(b"::Device1:", suffix, count=1)
        elif b" ERR " not in row:
            continue
        yield NAMES[match[2]], stamp, row[:match.start(2)] + b"codex" + suffix


def summary(snapshots, start):
    lines = {"kut": set(), "bench": set()}
    pairs = {key: set() for key in lines}
    reads = failed = 0
    for now, buf in snapshots:
        if buf is None:
            failed += 1
            continue
        reads += 1
        group = {key: bytearray() for key in lines}
        for key, stamp, row in split(buf, start, now):
            lines[key].add((stamp, row))
            group[key].extend(row)
        for key, body in group.items():
            for stamp, words in replies(bytes(body)):
                pairs[key].add((stamp, tuple(words.items())))
    result = {"reads": reads, "unreadable": failed}
    for key, rows in lines.items():
        valid = sorted(pairs[key])
        beats = [(stamp, value) for stamp, words in valid for reg, value in words if reg == 2840]
        maps = [(stamp, value) for stamp, words in valid for reg, value in words if reg == 2554]
        result[key] = dict(last_line=max((stamp for stamp, _ in rows), default=None),
                           tx=sum(b" Tx:" in row for _, row in rows),
                           errors=sum(b" ERR " in row for _, row in rows),
                           pairs=len(valid), last_reply=valid[-1][0] if valid else None,
                           map=maps[-1] if maps else None,
                           first_counter=beats[0] if beats else None,
                           last_counter=beats[-1] if beats else None)
    return result


def observe(path, seconds):
    stop = time.monotonic() + seconds
    while True:
        try:
            data = tail(path)
        except OSError:
            data = None
        yield datetime.now(), data
        remaining = stop - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(10, remaining))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("log", type=Path)
    cli.add_argument("--seconds", type=int, choices=[0, 60, 90, 180], default=0)
    args = cli.parse_args()
    start = datetime.now() - timedelta(seconds=0 if args.seconds else 120)
    print(json.dumps(summary(observe(args.log, args.seconds), start), default=str, indent=2))

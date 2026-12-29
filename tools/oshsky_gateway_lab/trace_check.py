"""Run just the FC03 frame parser on a single chronological MasterOPC log.

Input is already recorded bytes, never a socket. Output contains only counts.
No inference of freshness, client lifetime or bytes absent from the log.
"""
from collections import Counter
from datetime import datetime, timedelta
import json
import re
import sys

from .zero_stream import ReadStream, Rejected


LINE = re.compile(rb"^\[(.{23})\].*?codex::Device1:.*? (Tx|Rx): \[(\d{1,4})\] (.*)")
STAND = tuple(b" " + "Стенд:".encode(enc) for enc in ("cp1251", "utf-8"))
MS = timedelta(milliseconds=1)


def samples(lines):
    """Select one station. The caller must not join different log windows."""
    for line in lines:
        if b"codex:" not in line:
            continue
        match = LINE.match(line)
        if (not line.endswith(b"\n") or len(line) > 2048 or b" ERR " in line
                or not match):
            yield "break", None, b""
            continue
        try:
            at = datetime.strptime(match[1].decode("ascii"), "%d-%m-%Y %H:%M:%S.%f")
            data = bytes.fromhex(match[4].decode("ascii"))
            if len(data) != int(match[3]) or not data:
                raise ValueError
        except ValueError:
            yield "break", None, b""
            continue
        yield match[2].decode("ascii"), at, data


def check(lines):
    counts = Counter()
    parser = None
    for kind, at, data in samples(lines):
        if kind != "Rx":
            if parser is not None:
                counts["incomplete"] += 1
            parser = None
            if kind == "Tx":
                candidate = ReadStream()
                try:
                    candidate.request(data, 0)
                except Rejected:
                    counts["excluded_tx"] += 1
                    continue
                if len(data) != 8:
                    counts["excluded_tx"] += 1
                    continue
                counts["reads"] += 1
                parser, sent, first, zero = candidate, at, None, False
            continue
        if parser is None:
            counts["unpaired_rx"] += 1
            continue
        if first is None:
            first, zero = at, data[0] == 0
            if data == b"\x00":
                counts["single_zero"] += 1
        try:
            if at - first > 500 * MS:
                raise Rejected("fragment gap")
            frame = parser.reply(data, (at - sent) // MS)
        except Rejected:
            counts["rejected"] += 1
            parser = None
            continue
        if frame is not None:
            if frame[1] != 3:
                counts["exception"] += 1
            else:
                counts["after_zero" if zero else "unchanged"] += 1
            parser = None
    if parser is not None:
        counts["incomplete"] += 1
    return dict(counts)


def both(raw):
    lines = raw.splitlines(keepends=True)
    stand = (line.replace(name, b" codex:", 1)
             for line in lines if b"codex:" not in line
             for name in STAND if name in line)
    return {"station": check(lines), "stand": check(stand)}


if __name__ == "__main__":
    print(json.dumps(both(sys.stdin.buffer.read()), sort_keys=True))

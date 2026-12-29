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


def check(lines, events=None):
    counts = Counter()
    parser = None

    def note(reason):
        # Per-window diagnostics only. Keep neither addresses nor data words.
        if events is not None and zero:
            events.append(dict(sent=sent.isoformat(timespec="milliseconds"),
                               first=first.isoformat(timespec="milliseconds"),
                               expected=expected, first_size=first_size, received=received,
                               span_ms=(last - first) // MS, result=reason))

    for kind, at, data in samples(lines):
        if kind != "Rx":
            if parser is not None:
                counts["incomplete"] += 1
                note("next_request" if kind == "Tx" else "break")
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
                expected = 5 + 2 * int.from_bytes(data[4:6], "big")
                received = 0
            continue
        if parser is None:
            counts["unpaired_rx"] += 1
            continue
        if first is None:
            first, zero = at, data[0] == 0
            first_size = len(data)
            if data == b"\x00":
                counts["single_zero"] += 1
        received += len(data)
        last = at
        try:
            if at - first > 500 * MS:
                raise Rejected("fragment gap")
            frame = parser.reply(data, (at - sent) // MS)
        except Rejected as exc:
            counts["rejected"] += 1
            note(str(exc))
            parser = None
            continue
        if frame is not None:
            if frame[1] != 3:
                counts["exception"] += 1
                note("exception")
            else:
                counts["after_zero" if zero else "unchanged"] += 1
                note("valid_crc")
            parser = None
    if parser is not None:
        counts["incomplete"] += 1
        note("end_of_window")
    return dict(counts)


def both(raw, events=None):
    lines = raw.splitlines(keepends=True)
    stand = (line.replace(name, b" codex:", 1)
             for line in lines if b"codex:" not in line
             for name in STAND if name in line)
    return {key: check(source, None if events is None else events.setdefault(key, []))
            for key, source in (("station", lines), ("stand", stand))}


if __name__ == "__main__":
    print(json.dumps(both(sys.stdin.buffer.read()), sort_keys=True))

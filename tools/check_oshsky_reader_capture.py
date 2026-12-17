"""Check saved MasterOPC -> local simulator byte streams, never open a connection.

One complete unfiltered file per RTU-over-TCP connection, requests only.
This checks observed requests, not the OPC client's identity or access rights.
"""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import struct

from audit_oshsky_r1m import BINDINGS, BINDINGS_SHA
from oshsky_modbus_readonly import MAX_REGISTERS, crc16

REQUEST = struct.Struct(">BBHH")


def inventory():
    raw = BINDINGS.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != BINDINGS_SHA:
        raise ValueError("Unreviewed station map")
    groups, tags = {}, {}
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
        start = int(row["pdu"])
        span = range(start, start + int(row["words"]))
        groups.setdefault(int(row["base_order"]), set()).update(span)
        tags[start] = set(span)
    if len(tags) != 117 or len(groups) != 18:
        raise ValueError("Expected 117 tags and 18 reference groups")
    # Include gaps within each reviewed read block. The adjacent ranges for
    # the four run-time counters can be read together or separately.
    allowed = {n for group in groups.values() for n in range(min(group), max(group) + 1)}
    return tags, allowed


def inspect_stream(raw):
    tags, allowed = inventory()
    counters = [words for words in tags.values() if len(words) == 2]
    ends = {max(words) for words in tags.values()}
    covered, blocks = set(), set()
    if not raw:
        raise ValueError("Empty session")
    for offset in range(0, len(raw), 8):
        frame = raw[offset:offset + 8]
        error = f"Offset {offset}: "
        if len(frame) != 8:
            raise ValueError(error + "incomplete RTU request")
        unit, function, start, count = REQUEST.unpack_from(frame)
        if function != 3:
            raise ValueError(error + f"unexpected function 0x{function:02X}, expected FC03 only")
        if crc16(frame[:6]) != int.from_bytes(frame[6:], "little"):
            raise ValueError(error + "bad RTU CRC")
        if unit != 1 or not 1 <= count <= MAX_REGISTERS:
            raise ValueError(error + "wrong station or block length")
        span = set(range(start, start + count))
        if any(span & words and not words <= span for words in counters):
            raise ValueError(error + "incomplete two-word counter")
        if not span <= allowed or start not in tags or start + count - 1 not in ends:
            raise ValueError(error + "outside reviewed read blocks")
        blocks.add((start, count))
        covered.update(span)
    missing = sorted(start for start, words in tags.items() if not words <= covered)
    return dict(sha256=hashlib.sha256(raw).hexdigest(), fc03=len(raw) // 8,
                distinctBlocks=len(blocks), tagsCovered=len(tags)-len(missing),
                missingTagStarts=missing)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("streams", nargs="+", type=Path, help="Raw requests, one file per connection")
    args = parser.parse_args()
    reports, sources = [], []
    for path in args.streams:
        try:
            if any(path.samefile(other) for other in sources):
                raise ValueError("Same file supplied twice")
            sources.append(path)
            reports.append(inspect_stream(path.read_bytes()))
        except OSError:
            reports.append(dict(error="Cannot read capture file"))
        except ValueError as exc:
            reports.append(dict(error=str(exc)))
    complete = all(r.get("tagsCovered") == 117 for r in reports)
    print(json.dumps(dict(scope="saved requests to simulator only", sessions=reports,
                          completeInEverySession=complete, writeProtectionProven=False), indent=2))
    return 0 if complete else 1


if __name__ == "__main__":
    raise SystemExit(main())

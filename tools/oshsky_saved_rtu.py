"""Read saved MasterOPC RTU traces for one device, without any network access."""
import argparse
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from oshsky_modbus_readonly import crc16


def records(parts):
    # Chronological snapshots, including sliding logs. Require an exact overlap.
    last = []
    cycle = 0
    pending = None
    for part in parts:
        lines = part.splitlines(keepends=True)
        if lines and not lines[-1].endswith(b'\n'):
            lines.pop()
        offset = len(last)
        if not last or lines[:offset] != last:
            offset = 0
            if lines:
                for i, line in enumerate(last):
                    if line == lines[0] and len(last)-i >= 3 and last[i:] == lines[:len(last)-i]:
                        offset = len(last)-i
                        break
            if not offset:
                pending = None
                yield dict(kind='header')
        last = lines
        for line in lines[offset:]:
            match = re.search(rb'^\[(.{23})\].*?codex::Device1:.*? (Tx|Rx): \[(\d+)\] (.*)', line)
            if not match:
                if b' ERR ' in line and b'codex:' in line:
                    pending = None
                    yield dict(kind='header')
                continue
            ts, direction, length, data = match.groups()
            when = datetime.strptime(ts.decode(), '%d-%m-%Y %H:%M:%S.%f').replace(
                tzinfo=timezone(timedelta(hours=3)))
            try:
                frame = bytes.fromhex(data.decode())
            except ValueError:
                frame = b''
            valid = (len(frame) == int(length) and frame[:2] == b'\x01\x03'
                     and len(frame) >= 5 and crc16(frame) == 0)
            if direction == b'Tx':
                if pending or not valid or len(frame) != 8:
                    yield dict(kind='response', ok=False, reason='interrupted_or_invalid_tx')
                pending = None
                if valid and len(frame) == 8:
                    addr = int.from_bytes(frame[2:4], 'big')
                    count = int.from_bytes(frame[4:6], 'big')
                    if addr == 720:
                        cycle += 1
                    pending = addr, count, when
                continue
            if not pending or not valid or len(frame) != 5 + 2 * pending[1] or frame[2] != 2 * pending[1]:
                pending = None
                yield dict(kind='response', ok=False, reason='orphan_or_invalid_rx')
                continue
            addr, count, sent = pending
            pending = None
            yield dict(kind='response', ok=True, cycle=cycle, address=addr, count=count,
                       response_elapsed=when.timestamp(), response_utc=when.astimezone(timezone.utc).isoformat(),
                       latency_ms=round((when - sent).total_seconds() * 1000),
                       words=[int.from_bytes(frame[i:i+2], 'big') for i in range(3, len(frame)-2, 2)])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('parts', type=Path, nargs='+')
    for row in records(p.read_bytes() for p in parser.parse_args().parts):
        print(json.dumps(row))

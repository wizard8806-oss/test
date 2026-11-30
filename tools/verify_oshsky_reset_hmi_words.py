"""Check the separately stored native word counts for Oshsky's two reset transfers."""

import argparse
import struct
from pathlib import Path

from build_oshsky_sound_transfer import address, transfer_record
from skm_alarm_catalog import qs


def reset_word_counts(raw):
    mute = transfer_record()
    rows = [mute[1:]]
    for source, target, trigger in ((54500, 3790, 2255), (54501, 3791, 2256)):
        row = mute[1:].replace(address("LW", 54210), address("LW", source))
        row = row.replace(address("R", 2553), address("R", target))
        rows.append(row.replace(address("LB", 54210), address("LB", trigger)))
    if raw.count(bytes([3]) + b"".join(rows)) != 1:
        raise ValueError("Expected the three ordered native transfers, including mute")

    # SKTOOL 7.1 serializes the two reset counts outside the address records.
    # Their positions were verified by native edits to each row and a fresh reopen.
    panel = bytes(2) + struct.pack(">II", 600, 1024) + qs("DefaultHMI")
    if raw.count(panel) != 1 or raw.index(panel) < 8:
        raise ValueError("Expected a unique SK-102CE extended settings record")
    return struct.unpack_from(">II", raw, raw.index(panel) - 8)


def verify(raw):
    lengths = reset_word_counts(raw)
    if lengths != (1, 1):
        raise ValueError(f"Expected one WORD per transfer, saved lengths are {lengths}")
    return lengths


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    args = parser.parse_args()
    print("Verified reset transfer WORD counts:", *verify(args.project.read_bytes()))

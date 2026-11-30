"""Check the separately stored native word counts for Oshsky's two reset transfers."""

import argparse
import struct
from pathlib import Path

from build_oshsky_sound_transfer import address, transfer_record
from skm_alarm_catalog import qs


PANEL_SETTINGS = bytes(2) + struct.pack(">II", 600, 1024) + qs("DefaultHMI")


def native_transfer_list():
    mute = transfer_record()
    rows = [mute[1:]]
    for source, target, trigger in ((54500, 3790, 2255), (54501, 3791, 2256)):
        row = mute[1:].replace(address("LW", 54210), address("LW", source))
        row = row.replace(address("R", 2553), address("R", target))
        rows.append(row.replace(address("LB", 54210), address("LB", trigger)))
    return bytes([len(rows)]) + b"".join(rows)


def settings_offset(raw):
    if raw.count(PANEL_SETTINGS) != 1:
        raise ValueError("Expected a unique SK-102CE extended settings record")
    return raw.index(PANEL_SETTINGS)


def reset_word_counts(raw):
    if raw.count(native_transfer_list()) != 1:
        raise ValueError("Expected the three ordered native transfers, including mute")

    # SKTOOL 7.1 serializes the two reset counts outside the address records.
    # Their positions were verified by native edits to each row and a fresh reopen.
    offset = settings_offset(raw)
    if offset < 8:
        raise ValueError("Missing reset transfer lengths")
    return struct.unpack_from(">II", raw, offset - 8)


def verify(raw):
    lengths = reset_word_counts(raw)
    if lengths != (1, 1):
        raise ValueError(f"Expected one WORD per transfer, saved lengths are {lengths}")
    return lengths


def repair_saved_counts(raw):
    """Repair the measured r1/r1a/r1b native Save As, preserving every other byte."""
    lengths = reset_word_counts(raw)
    if lengths == (1, 1):
        return raw
    if lengths != (0, 39321600):
        raise ValueError(f"Unrecognized saved reset lengths {lengths}. Inspect native properties first")
    end = settings_offset(raw)
    updated = raw[:end - 8] + struct.pack(">II", 1, 1) + raw[end:]
    verify(updated)
    return updated


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--repair-to", type=Path, help="Write a new copy of a saved project")
    args = parser.parse_args()
    data = args.project.read_bytes()
    if args.repair_to:
        data = repair_saved_counts(data)
        with args.repair_to.open("xb") as output:
            output.write(data)
    print("Verified reset transfer WORD counts:", *verify(data))

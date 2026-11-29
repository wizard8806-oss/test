"""Prepare the panel-side observation words and verify the native SKTOOL sample group.

The fourth collector is created in SKTOOL's Historical data collector dialog.
Its five UInt16 item sets are R3780 × 20, LW54521 × 6, LW54500 × 2, LW54505
and LW60010. Run verify on the independently reopened Save As project.
"""
import argparse
from pathlib import Path
import re

from build_native_merge_r16 import macro_mirrors
from build_oshsky_selective_hmi import qs, word
from build_oshsky_sound_transfer import address, transfer_record
from prepare_telemetry_hmi_r19 import replace_records


PRESSURE = "Давление за 24 часа"
FAULT = "Oshsky_drive_faults"
RESET = "Oshsky_selective_reset"
UINT16 = qs("16-Bit Unsigned Int")
# Native header of the r3m collector: 120 samples at one-second intervals.
HEADER = bytes.fromhex("0000005a 0001 00000078 00 00000001 00000001")
REGISTERS = ([("R", n) for n in range(3780, 3800)] +
             [("LW", n) for n in (*range(54521, 54527), 54500, 54501, 54505, 60010)])
MIRROR = """    for (i=0u; i<5u; ++i) LocalWord[54521+i]=OshResetStatus[i];
    LocalWord[54526]=(LocalBit[2255] ? 1u : 0u) | (LocalBit[2256] ? 2u : 0u);
"""


def first_group(raw, expected_count):
    start = raw.index(qs(PRESSURE)) - len(HEADER)
    if raw[start-4:start] != word(expected_count):
        raise ValueError(f"Expected {expected_count} native historical collectors")
    if not start < raw.index(qs("Oshsky_sound_rearm")) < raw.index(HEADER + qs(FAULT)):
        raise ValueError("Unexpected collection order")
    return start


def fault_group_end(raw):
    start = raw.index(HEADER + qs(FAULT))
    last = raw.index(qs("DriveFault17"), start)
    kind = raw.index(UINT16, last)
    if raw.count(address("R", 3627), last, kind) != 1:
        raise ValueError("Unexpected end of the original native fault collector")
    limit = raw.index(qs("6720"), kind)
    return raw.index(qs("1000"), limit) + len(qs("1000"))


def observed_macro(raw):
    old, mirror = macro_mirrors(raw)
    if old != mirror or raw.count(old) != 2:
        raise ValueError("Native macro mirrors differ")
    c = old[4:].decode("utf-16-be").replace("\r", "")
    anchor = "    previousLink=online;\n}"
    if c.count(anchor) != 1 or "pending=26u" not in c:
        raise ValueError("Expected the r1a reset macro with local timeout reporting")
    for n in range(54521, 54527):
        if qs(f"LW{n}") in raw or re.search(rf"\b{n}\b", c):
            raise ValueError(f"Observation word LW{n} is occupied")
    updated = qs(c.replace(anchor, MIRROR + anchor).replace("\n", "\r\n"))
    return old, updated


def prepare(raw):
    first_group(raw, 3)
    if raw.count(address("R", 3780)) != 1 or qs(RESET) in raw:
        raise ValueError("Expected saved r1a before adding its reset polling group")
    old, updated = observed_macro(raw)
    return replace_records(raw, [(m.start(), old, updated) for m in re.finditer(re.escape(old), raw)])


def verify(original, reopened):
    alias = (qs("OshResetStatus") + qs("Batch 16-Bit Unsigned Int") + qs("40")
             + qs("R") + address("R", 3780) + bytes(4))
    packed_alias = "OshResetStatus#Batch 16-Bit Unsigned Int#40#R#R#3780#0:Fatek FB Series:6#1#".encode("utf-16-be")
    for descriptor in (alias, packed_alias):
        if original.count(descriptor) != 1 or reopened.count(descriptor) != 1:
            raise ValueError("Missing or changed 40-byte FATEK batch input")
    before, after = first_group(original, 3), first_group(reopened, 4)
    end = fault_group_end(original)
    group = reopened.index(HEADER + qs(RESET), after)
    if original[before:end] != reopened[after:group]:
        raise ValueError("One of the three existing collectors changed")
    following = original[end:end+48]
    stop = reopened.index(following, group)
    block = reopened[group:stop]
    positions = []
    for kind, number in REGISTERS:
        item = address(kind, number)
        if block.count(item) != 1:
            raise ValueError(f"Expected one native read of {kind}{number}")
        positions.append(block.index(item))
    if positions != sorted(positions) or block.count(UINT16) != len(REGISTERS):
        raise ValueError("Unexpected native channel order, type or extra channels")
    if qs(str(120*(20+2*len(REGISTERS)))) not in block:
        raise ValueError("Unexpected native sample storage size")
    native = transfer_record()[1:]
    records = [native]
    for local, dest, trigger in ((54500,3790,2255), (54501,3791,2256)):
        records.append(native.replace(address("LW",54210), address("LW",local))
                       .replace(address("R",2553), address("R",dest))
                       .replace(address("LB",54210), address("LB",trigger)))
    transfers = bytes([3]) + b"".join(records)
    if original.count(transfers) != 1 or reopened.count(transfers) != 1:
        raise ValueError("Mute/BootAck or a command transfer changed")
    _, expected = observed_macro(original)
    if tuple(macro_mirrors(reopened)) != (expected,expected):
        raise ValueError("Unexpected change in the saved panel macro")
    return len(REGISTERS)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    for name in ("prepare-observer", "verify"):
        sub = subs.add_parser(name)
        sub.add_argument("source", type=Path)
        sub.add_argument("project", type=Path)
    args = parser.parse_args()
    raw = args.source.read_bytes()
    if args.action == "prepare-observer":
        result = prepare(raw)
        with args.project.open("xb") as f:
            f.write(result)
    else:
        print(f"Verified {verify(raw, args.project.read_bytes())} native UInt16 channels")

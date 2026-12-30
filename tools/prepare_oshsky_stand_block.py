"""Prepare a private TEST_ONLY copy of the archived Stand project. No device I/O.

The existing ladder is retained, including all its original physical controls.
Never use this artifact as a download or as an operational polling profile.
"""
import argparse
from hashlib import sha256
from pathlib import Path

from audit_oshsky_r1m import checked, indexed, short, u16
from audit_oshsky_remote_writers import bus_audit
from build_cascade_r10 import bit, cmp, d, mov, r, w
from build_oshsky_cascade_r3 import assemble, network_inventory
from build_oshsky_native_fault import CORE
from check_oshsky_station_image import PANEL, check_space
from prepare_oshsky_r1q import CANDIDATE
from validate_telemetry_continuity import poll_rows


TEST_SHA = "b3a15792757d78608a8aa272d62acc507d78800859dea050fecbb89bcf4d27fc"
STAGE, BANK, COUNT = 2904, 3000, 80
ANCHOR = "96.AR166"
# These are native instruction operands, not Modbus addresses.
RTC, STATUS = 0x0340, 0x09f6  # R4128, WM1952
SLICES = ((2840, 1), (2329, 1), (2302, 7), (2500, 14), (2550, 5),
          (2800, 9), (2816, 9), (3610, 18))


def plan():
    """One scan of staging, then one conditional BT_M into the exported bank."""
    rows = []

    def add(name, body):
        rows.append((f"95.SB{len(rows)+1:03d} | LAB_ONLY_{name}", body))

    def copy(name, source, start, size):
        dest = r(STAGE + start)
        op = mov(dest, source, False) if size == 1 else w(0xf4ce, source, dest, size-1)
        add(name, w(0x4fe8) + op)

    # A new epoch also invalidates the clock reference after an adjustment.
    bad = bit("OR", 1952) + bit("OR", 1953) + bit("ORN", 1954) + bit("OR", 1955)
    add("CLOCK_EPOCH", bit("ORG", 1924) + bad + w(0xf096, r(STAGE+2)))
    add("SECOND", bit("ORG", 1922) + w(0xf097, r(STAGE)))
    for ch in (1, 2):
        # Same DONE, ERROR, slave/function and row checks as 65.T001, on
        # the separate analogue slots. A held DONE must count only once.
        gate = (bit("ORGN", 1924) + bit("AND", 602) + bit("ANDN", 601)
                + cmp("AND", "=", d(301), 256*ch+3) + cmp("AND", "=", d(300), ch+3))
        add(f"AI{ch}_DONE", gate + w(0x8fea, 0xf096, r(STAGE+2+ch)))
    copy("RTC_FLAGS", STATUS, 5, 1)
    copy("RTC_FIELDS", RTC, 6, 7)
    pos = 13
    for address, width in SLICES:
        copy(f"R{address}", r(address), pos, width)
        pos += width
    if pos != COUNT-3:
        raise ValueError("Layout mismatch")
    copy("TRAILER", r(STAGE), pos, 3)
    changed = cmp("ORG", "<>", r(STAGE), r(BANK), False) + bit("OR", 1924)
    add("PUBLISH", changed + w(0xf4ce, r(STAGE), r(BANK), COUNT-1))
    return rows


def prepare(pdw, skm):
    """Only accept the two pinned inputs, check references and reread the output."""
    if not __debug__:
        raise RuntimeError("Source checks require assertions")
    original, panel = checked(pdw, CANDIDATE), checked(skm, PANEL)
    a, before = indexed(original)
    check_space(a, before, panel)
    table = poll_rows(a["records"], 4)
    for ch in (1, 2):
        if tuple(table[CORE[ch+3]]) != (ch, 1, 1, 13, 208+4*ch, 4, 0x100f):
            raise ValueError("Different pressure table")
    delta = plan()
    candidate, _, size, remaining = assemble(
        original, *network_inventory(original), {}, {ANCHOR: delta})
    b, after = indexed(candidate)
    addition = {short(label): body for label, body in delta}
    keys = list(before)
    index = keys.index(ANCHOR)
    if (list(after) != keys[:index] + list(addition) + keys[index:]
            or after != {**before, **addition}
            or a["payload"] != b["payload"] or a["key"] != b["key"]
            or size != 2*99 or remaining != 2*2
            or (u16(b["image"], 262), u16(b["image"], 264)) != (20221, 2)):
        raise ValueError("Unexpected program change")
    # The legacy full audit does not know FUN15DP. Use the exact retained
    # networks and relocated metadata, check new destinations in the simulator.
    old = {k: after[k] for k in before}
    if bus_audit(before, a["records"], include_sources=True) != bus_audit(
            old, b["records"], include_sources=True):
        raise ValueError("Original communication tables changed")
    if pdw.read_bytes() != original or skm.read_bytes() != panel:
        raise ValueError("Input changed")
    if sha256(candidate).hexdigest() != TEST_SHA:
        raise ValueError("Different offline artifact")
    return candidate


def inspect_vendor(candidate, dll):
    """Check all added networks with the pinned offline code/node converter."""
    from check_fatek_network_graph import GraphChecker
    from render_fatek_network_01 import render

    graph = GraphChecker(dll)
    _, codes = indexed(candidate)
    for label, body in plan():
        actual = codes[short(label)]
        if actual != body or graph.require(actual)["canonicalHex"] != actual.hex():
            raise ValueError("Network round trip changed " + label)
        yield label, render(actual, dll)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdw", type=Path)
    parser.add_argument("skm", type=Path)
    parser.add_argument("dll", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not args.out.name.endswith("_TEST_ONLY.pdw"):
        parser.error("Use a new *_TEST_ONLY.pdw file")
    result = prepare(args.pdw, args.skm)
    for title, text in inspect_vendor(result, args.dll):
        print(title, text, sep="\n")
    with args.out.open("xb") as stream:
        stream.write(result)
    if args.out.read_bytes() != result:
        raise ValueError("Saved copy differs")
    print(len(result), sha256(result).hexdigest())

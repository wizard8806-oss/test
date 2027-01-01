"""Private lab projects for four pressure receipts. Never download either copy.

Build on the pinned archive, not on top of a previous telemetry variant.
The original control networks remain present. The optional simulation copy
replaces only the bus worker and four of its descriptor initializers.
"""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

from audit_oshsky_r1m import checked, indexed, short, u16
from audit_oshsky_remote_writers import bus_audit
from build_cascade_r10 import bit, cmp, d, mov, r, w
from build_oshsky_cascade_r3 import assemble, network_inventory
from build_oshsky_native_fault import CORE
from check_oshsky_station_image import PANEL, check_space
from prepare_oshsky_stand_block import ANCHOR, CANDIDATE, RTC, STAGE, STATUS, plan
from validate_telemetry_continuity import poll_rows

COUNT, BANK = 26, 3000
INPUTS = (212, 216, 217, 218)
TEST_VALUES = (330, 340, 357, 369)
WORKER = "65.00 | MODBUS_MASTER_POLL#1"


def quad_plan():
    # Reuse only the epoch and 32-bit second counter, not the old layout.
    rows = plan()[:2]
    for i, src in enumerate(INPUTS):
        count = STAGE + 11 + 3*i
        # TU on physical DONE precedes row qualification, so a held signal
        # cannot mint another event by changing the slot or slave tag.
        gate = (w(0xe000) + bit("ORG", 602) + w(0xcffb) + bit("AND", 630+i)
                + bit("ANDN", 1924) + cmp("AND", "=", d(300), 4+i))
        data = (mov(r(count+1), d(src), False) + mov(r(count+2), r(STAGE), False)
                + w(0xf496, r(count)))
        rows.append((f"95.SB00{3+i} | LAB_ONLY_PRESSURE_{i+1}", gate+data))
    clock = (bit("ORG", 1924) + bit("ORN", 1924) + mov(r(STAGE+3), STATUS, False)
             + w(0xf4ce, RTC, r(STAGE+4), 6, 0xf4ce, r(STAGE), r(STAGE+23), 2))
    rows.append(("95.SB007 | LAB_ONLY_RTC_BOUNDARY", clock))
    changed = cmp("ORG", "<>", r(STAGE), r(BANK), False) + bit("OR", 1924)
    rows.append(("95.SB008 | LAB_ONLY_PUBLISH", changed + w(0xf4ce, r(STAGE), r(BANK), COUNT-1)))
    return rows


def injection():
    # The SIM-only inputs take the place of four unused descriptor copies.
    # The simulated worker supplies a slot and tag for five pulses per drive.
    edits = {f"65.CNF{3+i:03}": w(0x4fe8) + mov(d(src), TEST_VALUES[i])
             for i, src in enumerate(INPUTS)}
    edits[WORKER] = bit("ORG", 1922) + cmp("AND", "<", r(2840), 20) + bit("OUT", 602)
    rows = []
    for ch in (4, 3, 2, 1):
        gate = cmp("ORG", "<", r(2840), 5*ch)
        rows.append((f"95.SQSIM{ch} | SIM_ONLY", gate + mov(d(300), 3+ch) + mov(d(301), 256*ch+3)))
    return edits, rows


def build(pdw, skm, *, simulate=False):
    if not __debug__:
        raise RuntimeError("Source checks require assertions")
    raw, panel = checked(pdw, CANDIDATE), checked(skm, PANEL)
    a, original = indexed(raw)
    writers, _ = check_space(a, original, panel)
    table = poll_rows(a["records"], 4)
    for i, dest in enumerate(INPUTS):
        if (tuple(table[CORE[i+4]]) != (i+1, 1, 1, 13, dest, 4, 0x100f)
                or {short(k) for k in writers[f"D{dest}"]} != {"65.00"}):
            raise ValueError("Pressure mapping changed")
    edits, sim = injection() if simulate else ({}, [])
    inserts = {ANCHOR: quad_plan()}
    if simulate:
        inserts[WORKER] = sim
    result, _, size, free = assemble(raw, *network_inventory(raw), edits, inserts)
    b, codes = indexed(result)
    expected = {}
    for name, code in original.items():
        for label, body in inserts.get(name, []):
            expected[short(label)] = body
        expected[name] = edits.get(name, code)
    if (list(codes.items()) != list(expected.items()) or len(codes) != 2679+len(sim)
            or a["payload"] != b["payload"] or a["key"] != b["key"]
            or (size, free) != (200, 2)
            or (u16(b["image"], 262), u16(b["image"], 264)) != (20222, 1)
            or bus_audit(original, a["records"], include_sources=True) !=
            bus_audit(original, b["records"], include_sources=True)):
        raise ValueError("Unexpected change in test project")
    if raw != pdw.read_bytes() or panel != skm.read_bytes():
        raise ValueError("Input changed")
    return result


def check_graph(candidate, dll, simulate):
    from check_fatek_network_graph import GraphChecker
    graph = GraphChecker(dll)
    _, codes = indexed(candidate)
    edits, sim = injection() if simulate else ({}, [])
    edits.update((short(label), code) for label, code in quad_plan()+sim)
    for name, code in edits.items():
        if codes[name] != code or graph.require(code)["canonicalHex"] != code.hex():
            raise ValueError("Network changed on round trip " + name)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("pdw", "skm", "dll"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    suffix = "_SIM_TEST_ONLY.pdw" if args.simulate else "_FULL_TEST_ONLY.pdw"
    if not args.out.name.endswith(suffix):
        parser.error("Expected new *" + suffix)
    candidate = build(args.pdw, args.skm, simulate=args.simulate)
    check_graph(candidate, args.dll, args.simulate)
    with args.out.open("xb") as stream:
        stream.write(candidate)
    if args.out.read_bytes() != candidate:
        raise ValueError("Saved copy differs")
    print(len(candidate), sha256(candidate).hexdigest())

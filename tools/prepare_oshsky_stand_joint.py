"""Build offline diagnostic PDWs from a pinned archive. Never download either.

The FULL variant coalesces contiguous first-scan descriptor copies; no polling
row or original source word changes. SIM replaces the bus by generated inputs.
"""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

from audit_oshsky_r1m import checked, indexed, short, u16
from audit_oshsky_remote_writers import bus_audit
from build_cascade_r10 import bit, cmp, d, mov, r, w
from build_oshsky_cascade_r3 import assemble, network_inventory
from build_oshsky_native_fault import AUX, CORE, TABLE
from build_oshsky_without_cl50 import remove_reviewed_networks
from check_oshsky_station_image import PANEL, check_space
from prepare_oshsky_stand_quad import (ANCHOR, BANK, CANDIDATE, INPUTS, STAGE,
                                      TEST_VALUES, WORKER, quad_plan)
from validate_telemetry_continuity import poll_rows

COUNT = 78
SIM_HZ = (0, 124, 293, 376)
STATUS_WORDS = (0, 1, 2, 3)  # Distinct synthetic words, not a drive bit map.
BOOT = tuple(f"65.CNF{i:03}" for i in range(3, 21))
AUX_WRITERS = tuple(f"65.CNF{i:03}" for i in range(28, 38))
GROUPS = ((0, 1), (1, 1), (2, 2), (4, 1), (5, 3), (8, 2), (10, 4), (14, 3), (17, 1))


def descriptor(slot, length):
    rows = (CORE + AUX)[slot:slot+length]
    if rows != tuple(range(rows[0], rows[0]+length)):
        raise ValueError("Non-contiguous source")
    # Native BT_M transfers n+1 words. Keep the exact final overlap of each
    # run, including the old final write one word beyond the last descriptor.
    return bit("ORG", 1924) + w(0xf4ce, 0x2804+14*rows[0], r(TABLE+2+7*slot), 7*length)


def compact_plan():
    return [(BOOT[start]+f" | LAB_INIT_SLOTS_{start}_{start+length-1}", descriptor(start, length))
            for start, length in GROUPS]


def joint_plan():
    rows = quad_plan()[:6]
    always = bit("ORG", 1924) + bit("ORN", 1924)
    clock = quad_plan()[6][1]
    assert clock.endswith(w(0xf4ce, r(STAGE), r(STAGE+23), 2))
    rows.append(("95.SJ007 | LAB_ONLY_CLOCK", clock[:-8]))
    data = always + mov(r(STAGE+23), r(2840), False) + mov(r(STAGE+24), r(2329), False)
    for source, dest, length in ((2300, 25, 9), (2500, 34, 14), (2550, 48, 5)):
        data += w(0xf4ce, r(source), r(STAGE+dest), length-1)
    rows.append(("95.SJ008 | LAB_ONLY_STATION", data))
    drives = always + b"".join(mov(r(STAGE+53+i), r(2800+8*i), False) for i in range(4))
    drives += w(0xf4ce, r(3610), r(STAGE+57), 17, 0xf4ce, r(STAGE), r(STAGE+75), 2)
    rows.append(("95.SJ009 | LAB_ONLY_DRIVES_END", drives))
    changed = cmp("ORG", "<>", r(STAGE), r(BANK), False) + bit("OR", 1924)
    rows.append(("95.SJ010 | LAB_ONLY_PUBLISH", changed + w(0xf4ce, r(STAGE), r(BANK), COUNT-1)))
    return rows


def simulated_bus(*, overlap=False):
    always = bit("ORG", 1924) + bit("ORN", 1924)
    rows = [("95.SJAI | SIM_ONLY",
             always+b"".join(mov(d(a), n) for a, n in zip(INPUTS, TEST_VALUES, strict=True)))]
    for i, hz in enumerate(SIM_HZ):
        base = 2800+8*i
        response = ((base, STATUS_WORDS[i]), (base+1, 7 if i == 2 else 0),
                    (base+3, hz), (base+6, hz))
        rows.append((f"95.SJDATA{i} | SIM_ONLY",
                     always + b"".join(mov(r(a), v) for a, v in response)))
    # Only the most recent successful main response can clear a drive fault.
    rows.append(("95.SJCLEAR | SIM_ONLY", cmp("ORG", ">", r(2840), 23) + mov(r(2817), 0)))
    schedule = (0, 4, 1, 5, 2, 6, 3, 7, 2)
    for i in reversed(range(len(schedule))):
        slot = schedule[i]
        gate = cmp("ORG", "<", r(2840), 3*(i+1))
        # Keep the tag and slot fixed from the instant DONE rises to
        # its release. Permit a deliberate violation in the negative run.
        if not overlap:
            gate += bit("ANDN", 602)
        rows.append((f"95.SJSIM{i} | SIM_ONLY", gate + mov(d(300), slot)
                     + mov(d(301), 256*(slot%4+1)+3)))
    done = bit("ORG", 1922) + cmp("AND", "<", r(2840), 27) + bit("OUT", 602)
    return rows, done


def build(pdw, skm, dll, *, simulate=False, overlap=False):
    from check_fatek_network_graph import GraphChecker
    if not __debug__:
        raise RuntimeError("Source checks require assertions")
    raw, panel = checked(pdw, CANDIDATE), checked(skm, PANEL)
    a, original = indexed(raw)
    writers, _ = check_space(a, original, panel)
    table = poll_rows(a["records"], 4)
    for i, dest in enumerate(INPUTS):
        if (tuple(table[CORE[i+4]]) != (i+1, 1, 1, 13, dest, 4, 0x100f)
                or {short(k) for k in writers[f"D{dest}"]} != {"65.00"}):
            raise ValueError("Different analogue input")
    removed = {name: descriptor(i, 1) for i, name in enumerate(BOOT)}
    if simulate:
        # In SIM only the eight fixed slots are injected. The ten rotating
        # descriptor writes are disconnected with the simulated bus worker.
        removed.update({k: original[k] for k in AUX_WRITERS})
    reduced, _ = remove_reviewed_networks(raw, removed)
    inserts = {"65.CNF021": compact_plan(), ANCHOR: joint_plan()}
    edits = {}
    if simulate:
        inserts[WORKER], edits[WORKER] = simulated_bus(overlap=overlap)
    projected = {}
    for name, body in original.items():
        if name not in removed:
            projected.update((short(label), code) for label, code in inserts.get(name, ()))
            projected[name] = edits.get(name, body)
    result, _, _, free = assemble(reduced, *network_inventory(reduced), edits, inserts)
    b, codes = indexed(result)
    if (list(codes.items()) != list(projected.items()) or a["payload"] != b["payload"]
            or a["key"] != b["key"] or free < 0 or u16(b["image"], 264)*2 != free
            or u16(b["image"], 262) + free//2 != 20223
            or bus_audit(original, a["records"], include_sources=True) !=
            bus_audit(original, b["records"], include_sources=True)):
        raise ValueError("Unexpected project change")
    graph = GraphChecker(dll)
    for group in inserts.values():
        edits.update((short(label), body) for label, body in group)
    for name, body in edits.items():
        if codes[name] != body or graph.require(body)["canonicalHex"] != body.hex():
            raise ValueError("Network conversion failed " + name)
    if pdw.read_bytes() != raw or skm.read_bytes() != panel:
        raise ValueError("Inputs changed")
    print("networks", len(codes), "free", free//2, "graph", len(edits))
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("pdw", "skm", "dll"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--overlap", action="store_true", help="SIM negative case with slot change during DONE")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.overlap and not args.simulate:
        parser.error("--overlap requires --simulate")
    suffix = "_SIM_TEST_ONLY.pdw" if args.simulate else "_FULL_TEST_ONLY.pdw"
    if not args.out.name.endswith(suffix):
        parser.error("Expected a new *" + suffix)
    candidate = build(args.pdw, args.skm, args.dll, simulate=args.simulate, overlap=args.overlap)
    with args.out.open("xb") as target:
        target.write(candidate)
    if args.out.read_bytes() != candidate:
        raise ValueError("Saved copy differs")
    print(len(candidate), sha256(candidate).hexdigest())

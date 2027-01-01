"""Build isolated one-request TEST_ONLY lab copies. Never transfer to equipment.

The caller supplies the same archives as the guard experiment. The original
control rungs remain, and the SIM experiment substitutes fictitious responses.
"""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

from audit_oshsky_r1m import checked, indexed, opc_words, short, u16
from build_cascade_r10 import mov, r, w
from build_oshsky_cascade_r3 import assemble, network_inventory
from check_oshsky_station_image import blocks, bus_audit, dependencies, panel_words
from compact_oshsky_stand_boot import compact
from prepare_oshsky_stand_guard import (
    BANK, STAGE, CANDIDATE, PANEL, build as guard_build, guard_plan,
)

SCRATCH = 1000
BODY = 78
LENGTH = BODY+2
BYTES = 2*BODY


def crc_plan():
    rows = guard_plan()
    (label, old) = rows[-1]
    # In this variant the two external marker words now carry the
    # two bytes returned by CRC16. Never mix the two reader protocols.
    gate = old[:10]
    assert gate == w(0xf47f, 0x18, r(STAGE), r(BANK), 0xaf94)
    # Poison a result word first so an absent result cannot reuse the old sum.
    prepare = mov(r(STAGE+BODY), 65535)
    unpack = w(0xf578, BYTES, r(STAGE), r(SCRATCH))
    checksum = w(0xf575, BYTES, r(SCRATCH), r(STAGE+BODY))
    commit = w(0xf4ce, r(STAGE), r(BANK), LENGTH-1)
    return rows[:-1] + [("95.SC001 | LAB_CRC", gate+prepare+unpack+checksum),
                        (label, gate+commit)]


def check_scratch(raw, hmi):
    project, codes = indexed(raw)
    reads, writes = dependencies(codes, bus_audit(codes, project["records"], include_sources=True))
    used = reads.keys() | writes.keys() | panel_words(hmi) | opc_words().keys()
    for start, length in blocks({}):
        used.update(f"R{i}" for i in range(start, start+length))
    image = project["image"]
    operands = {int.from_bytes(image[i:i+2], "big")
                for i in range(512, u16(image, 270), 2)}
    for address in range(SCRATCH-1, SCRATCH+BYTES+1):
        assert f"R{address}" not in used and r(address) not in operands
    assert SCRATCH+BYTES < STAGE and STAGE+LENGTH < BANK and BANK+LENGTH == 3080


def build(pdw, panel, dll, *, simulate=False, overlap=False):
    from check_fatek_network_graph import GraphChecker
    if not __debug__ or overlap and not simulate:
        raise ValueError("Assertions and isolated SIM required for overlap")
    raw, hmi = checked(pdw, CANDIDATE), checked(panel, PANEL)
    check_scratch(raw, hmi)
    guarded = guard_build(pdw, panel, dll, simulate=simulate, overlap=overlap)
    base = compact(guarded, dll)
    before, codes = indexed(base)
    rows = crc_plan()
    key = short(rows[-1][0])
    assert key == "95.SJ010" and codes[key] == guard_plan()[-1][1]
    result, _, delta, remaining = assemble(
        base, *network_inventory(base), {key: rows[-1][1]}, {key: [rows[-2]]})
    after, actual = indexed(result)
    index = list(codes).index(key)
    expected = list(codes.items())
    expected[index:index+1] = [(short(label), body) for label, body in rows[-2:]]
    assert list(actual.items()) == expected
    assert before["payload"] == after["payload"] and before["key"] == after["key"]
    assert delta == 20 and u16(after["image"], 264)*2 == remaining >= 0
    assert u16(after["image"], 262)+remaining//2 == 20223
    graph = GraphChecker(dll)
    for label, code in rows:
        assert actual[short(label)] == code and graph.require(code)["canonicalHex"] == code.hex()
    assert pdw.read_bytes() == raw and panel.read_bytes() == hmi
    print("CRC networks", len(actual), "free", remaining//2, "graph", len(rows))
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("pdw", "panel", "dll"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--overlap", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not args.out.name.endswith("_SIM_TEST_ONLY.pdw" if args.simulate else "_FULL_TEST_ONLY.pdw"):
        parser.error("Expected a new lab file with a FULL or SIM TEST_ONLY suffix")
    data = build(args.pdw, args.panel, args.dll, simulate=args.simulate, overlap=args.overlap)
    with args.out.open("xb") as stream:
        stream.write(data)
    if args.out.read_bytes() != data:
        raise ValueError("Saved copy differs")
    print(len(data), sha256(data).hexdigest())

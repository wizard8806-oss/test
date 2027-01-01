"""Lab only. Add publication guards to the 78-word offline joint experiment.

Keep the historic drive, alarm and interlock consumers intact. Invalidate the
telemetry reference if one of their main pulses lacks a physical DONE edge.
Never use these copies with equipment.
"""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

from audit_oshsky_r1m import checked, dependencies, indexed, opc_words, short, u16
from audit_oshsky_remote_writers import bus_audit
from build_cascade_r10 import bit, mov, r, w
from build_oshsky_cascade_r3 import assemble, network_inventory
from prepare_oshsky_stand_joint import (
    BANK, COUNT, STAGE, CANDIDATE, PANEL, build as joint_build, joint_plan,
)

EDGE = 1888
END, BEGIN = BANK+COUNT, BANK+COUNT+1


def guard_plan():
    old = joint_plan()
    # TU acts on the unqualified coil, even during startup or a failed result.
    # The original rung for M630+i separately checks success and slave/FC.
    rising = w(0xe000) + bit("ORG", 602) + w(0xcffb)
    edge = rising + bit("ANDN", 1924) + bit("OUT", EDGE)
    any_main = bit("ORG", 1744) + b"".join(bit("OR", n) for n in range(1745, 1748))
    distrust = any_main + bit("ANDN", EDGE) + w(0xf496, r(STAGE+2))
    result = old[:2] + [("95.SG001 | LAB_DONE", edge), ("95.SG002 | LAB_REBASE", distrust)]
    for i, (label, code) in enumerate(old[2:6]):
        tag = bit("AND", 630+i)
        prefix = rising + tag + bit("ANDN", 1924)
        assert code.startswith(prefix)
        result.append((label, bit("ORG", EDGE) + tag + code[len(prefix):]))
    result.extend(old[6:-1])
    label, publish = old[-1]
    copy = w(0xf4ce, r(STAGE), r(BANK), COUNT-1)
    assert publish.endswith(copy)
    # Two extra single-word moves bracket BT_M. The direction in which BT_M
    # copies the body need not be known. Both markers are outside that copy.
    result.append((label, publish[:-len(copy)] + mov(r(BEGIN), r(STAGE), False)
                   + copy + mov(r(END), r(STAGE), False)))
    return result


def build(pdw, panel, dll, *, simulate=False, overlap=False):
    from check_fatek_network_graph import GraphChecker
    if not __debug__ or overlap and not simulate:
        raise ValueError("Require assertions and isolated SIM for overlap")
    raw, hmi = checked(pdw, CANDIDATE), checked(panel, PANEL)
    a, original = indexed(raw)
    reads, writes = dependencies(original, bus_audit(original, a["records"], include_sources=True))
    assert f"M{EDGE}" not in reads.keys() | writes.keys() | opc_words().keys()
    image = a["image"]
    assert not any(int.from_bytes(image[n:n+2], "big") & 4095 == 0x810+EDGE
                   for n in range(512, u16(image, 270), 2))
    assert all(f"M{EDGE}".encode(enc) not in hmi for enc in ("utf-16-le", "utf-16-be", "ascii"))
    # The joint builder checks the full interval R2904..3079 before allocation.
    base = joint_build(pdw, panel, dll, simulate=simulate, overlap=overlap)
    saved, old = indexed(base)
    plan = {short(k): v for k, v in guard_plan()}
    previous = {short(k): v for k, v in joint_plan()}
    assert all(old[k] == v for k, v in previous.items())
    edits = {k: v for k, v in plan.items() if k in old and old[k] != v}
    added = [(k, v) for k, v in guard_plan() if short(k) not in old]
    assert len(edits) == 5 and len(added) == 2
    expected = {}
    for k, v in old.items():
        if k == "95.SB003":
            expected.update((short(name), body) for name, body in added)
        expected[k] = edits.get(k, v)
    result, _, delta, remaining = assemble(
        base, *network_inventory(base), edits, {"95.SB003": added})
    final, codes = indexed(result)
    assert list(codes.items()) == list(expected.items())
    assert [codes[k] for k in codes if k in plan] == list(plan.values())
    assert final["payload"] == saved["payload"] and final["key"] == saved["key"]
    assert delta == 12 and remaining >= 0 and u16(final["image"], 264)*2 == remaining
    graph = GraphChecker(dll)
    for code in plan.values():
        assert graph.require(code)["canonicalHex"] == code.hex()
    assert pdw.read_bytes() == raw and panel.read_bytes() == hmi
    print("guard networks", len(codes), "free", remaining//2, "graph", len(plan))
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("pdw", "panel", "dll"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--overlap", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    suffix = "_SIM_TEST_ONLY.pdw" if args.simulate else "_FULL_TEST_ONLY.pdw"
    if not args.out.name.endswith(suffix):
        parser.error("Expected a new *" + suffix)
    data = build(args.pdw, args.panel, args.dll, simulate=args.simulate, overlap=args.overlap)
    with args.out.open("xb") as stream:
        stream.write(data)
    if data != args.out.read_bytes():
        raise ValueError("Readback mismatch")
    print(len(data), sha256(data).hexdigest())

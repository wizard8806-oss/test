"""Build a private lab-only derivative of the pinned 80-word Stand project.

No PLC or transport. Retains the original controls. Never download this copy.
"""
import argparse
from hashlib import sha256
from pathlib import Path

from audit_oshsky_r1m import checked, indexed, short, u16
from audit_oshsky_remote_writers import bus_audit
from build_cascade_r10 import bit, cmp, d, r, w
from build_oshsky_cascade_r3 import assemble, network_inventory
from prepare_oshsky_stand_block import ANCHOR, CANDIDATE, STAGE, plan, prepare

PRESSURE_SHA = "86374b1a040e25c6eac98b0f8543544bbf960995e6f4b05850eb0135d50a34c2"
COUNT = 84
BANK = 3080 - COUNT
SAMPLE = ((77, 78), (79, 80))  # raw input, tick of receipt in each channel


def pressure_plan():
    rows = plan()
    for ch, (raw, tick) in enumerate(SAMPLE, 1):
        # TU tests the physical DONE *bit* before qualification. Changing
        # row/tag or clearing ERROR with DONE stuck high cannot mint a sample.
        gate = (w(0xe000) + bit("ORG", 602) + w(0xcffb) + bit("AND", 629+ch)
                + bit("ANDN", 1924) + cmp("AND", "=", d(300), ch+3))
        save = w(0xf4ac, d(208+4*ch), r(STAGE+raw),
                 0xf4ac, r(2840), r(STAGE+tick), 0xf496, r(STAGE+2+ch))
        rows[ch+1] = (f"95.SB00{ch+2} | LAB_ONLY_CAPTURE_AI{ch}", gate + save)
    rows[-2] = (rows[-2][0], w(0x4fe8, 0xf4ce, r(STAGE), r(STAGE+COUNT-3), 2))
    changed = cmp("ORG", "<>", r(STAGE), r(BANK), False) + bit("OR", 1924)
    rows[-1] = (rows[-1][0], changed + w(0xf4ce, r(STAGE), r(BANK), COUNT-1))
    # A branch for both states of the first-scan bit drives several
    # independent outputs. No dependency on which second comes first.
    merged = []
    for start, stop in ((4, 9), (9, 15)):
        assert all(body[:2] == w(0x4fe8) for _, body in rows[start:stop])
        code = bit("ORG", 1924) + bit("ORN", 1924)
        code += b"".join(body[2:] for _, body in rows[start:stop])
        merged.append((rows[start][0].split(" | ")[0] + " | LAB_ONLY_GROUP", code))
    return rows[:4] + merged + rows[-1:]


def build(pdw, skm, prototype):
    baseline = prepare(pdw, skm)
    if prototype.read_bytes() != baseline:
        raise ValueError("Expected the exact 80-word test copy")
    raw = checked(pdw, CANDIDATE)
    a, original = indexed(raw)
    rows = pressure_plan()
    result, _, size, free = assemble(raw, *network_inventory(raw), {}, {ANCHOR: rows})
    b, codes = indexed(result)
    extra = {short(label): body for label, body in rows}
    order = list(original)
    at = order.index(ANCHOR)
    order[at:at] = extra
    if (list(codes) != order or codes != {**original, **extra}
            or a["payload"] != b["payload"] or a["key"] != b["key"]
            or size != 196 or free != 6
            or (u16(b["image"], 262), u16(b["image"], 264)) != (20220, 3)
            or bus_audit(original, a["records"], include_sources=True) !=
            bus_audit(original, b["records"], include_sources=True)):
        raise ValueError("Unexpected project change")
    if prepare(pdw, skm) != baseline or prototype.read_bytes() != baseline:
        raise ValueError("Changed input")
    if sha256(result).hexdigest() != PRESSURE_SHA:
        raise ValueError("Unexpected project hash")
    return result


def check_graph(result, dll):
    from check_fatek_network_graph import GraphChecker
    graph = GraphChecker(dll)
    _, codes = indexed(result)
    for label, body in pressure_plan():
        actual = codes[short(label)]
        if actual != body or graph.require(actual)["canonicalHex"] != actual.hex():
            raise ValueError("Network round trip failed " + label)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("pdw", "skm", "prototype", "dll"):
        p.add_argument(name, type=Path)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    if not args.out.name.endswith("_TEST_ONLY.pdw"):
        p.error("Use a new *_TEST_ONLY.pdw")
    candidate = build(args.pdw, args.skm, args.prototype)
    check_graph(candidate, args.dll)
    with args.out.open("xb") as f:
        f.write(candidate)
    if args.out.read_bytes() != candidate:
        raise ValueError("Saved copy differs")
    print(len(candidate), sha256(candidate).hexdigest())

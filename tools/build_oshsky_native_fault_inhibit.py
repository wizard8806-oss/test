"""Prepare a separate r1k-derived candidate; no equipment communication."""
import hashlib
from build_cascade_r10 import bit, cmp, d, mov, r, w
from build_oshsky_cascade_r3 import assemble, network_inventory

SOURCE_SHA = "d356e818c65bd11b7d8834953a2518ee2935eed45d681a05b9528f223d02f67e"


def fault_record(pump):
    if pump not in range(1, 5):
        raise ValueError("Physical pump must be 1..4")
    i = pump - 1
    return (bit("ORG", 1744 + i) + bit("ANDN", 1924)
            + cmp("AND", "<>", r(2801 + 8 * i), 0)
            + cmp("AND", "<>", r(2801 + 8 * i), r(3612 + i), False)
            + mov(r(3628), 1))


def latch_fault(code, pump):
    if code != fault_record(pump):
        raise ValueError("Expected exact native fresh-fault event record")
    i = pump - 1
    prefix = (bit("ORG", 1744 + i) + bit("ANDN", 1924)
              + cmp("AND", "<>", r(2801 + 8 * i), 0))
    # Share only the fresh nonzero predicate. The original changed-code event
    # retains its extra comparison, so a repeated fault does not rearm sound.
    return (prefix + w(0xc400, 0x8fea) + mov(d(3601 + i), 1)
            + w(0x6400) + code[len(prefix):])


def boot_zeros(registers):
    return (bit("ORG", 1924) + w(0xc400, 0x8fea)
            + mov(r(registers[0]), 0)
            + b"".join(w(0x6400) + mov(r(reg), 0) for reg in registers[1:]))


def build(raw):
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA:
        raise ValueError("Expected saved r1k; preserve newer actual program separately")
    part, rows, codes, bounds = network_inventory(raw)
    if codes["65.CSR002"] != boot_zeros(tuple(range(3787, 3793))):
        raise ValueError("Unexpected original reset boot network")
    if codes["65.CSR003"] != boot_zeros(tuple(range(3793, 3797))):
        raise ValueError("Unexpected original reset boot replies")
    # All four command mailboxes are unconditionally drained during the boot
    # scan, which cannot accept them. R3796 is republished from retained D3601.
    # BASE_SEQ is assigned in phase8 before it is read in phase4; retain that
    # authoritative assignment rather than its unused boot display value.
    edits = {"65.CSR002": boot_zeros((3788, 3789)),
             "65.CSR003": boot_zeros((3794, 3795))}
    for pump in range(1, 5):
        matches = [key for key, value in codes.items() if value == fault_record(pump)]
        if len(matches) != 1:
            raise ValueError("Expected one native fresh fault record per pump")
        edits[matches[0]] = latch_fault(codes[matches[0]], pump)
    result, added, delta, free = assemble(raw, part, rows, codes, bounds, edits, {})
    if added or delta != 0 or free != 8:
        raise ValueError("Unexpected capacity or network change")
    _, _, saved, _ = network_inventory(result)
    if saved != {key: edits.get(key, code) for key, code in codes.items()}:
        raise ValueError("Unexpected change outside six reviewed networks")
    return result

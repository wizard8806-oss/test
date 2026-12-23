"""Build an offline Oshsky r1q with the existing ten-read cycle on every pass.

The four snapshots and four pressures stay in their slots. Rotate the remaining
five pairs even when all four snapshots are fresh. Do not change any timer,
quality test, drive command, communication owner or initial data.
"""
from audit_oshsky_r1m import (
    PDW, SKM, checked, dependencies, hmi_references, indexed, opc_words,
)
from audit_oshsky_remote_writers import bus_audit
from build_cascade_r10 import bit, cmp, mov, r
from build_oshsky_native_fault import AUX
from build_oshsky_without_cl50 import remove_reviewed_networks
from prepare_oshsky_r1n import offline_cli
from validate_telemetry_continuity import poll_rows

CANDIDATE = "55251deb2f02e13c7b15b722f49a4ce76b68ca30c7a0d6a0634c31f16b9085e3"
POLL = "65.00 | MODBUS_MASTER_POLL#1"


def long_cycle_overrides():
    entry = cmp("ORG", "=", r(3080), 1) + cmp("AND", "<>", r(3631), 1)
    all_fresh = entry + b"".join(bit("AND", n) for n in range(1748, 1752))
    return {
        "65.CNF026": all_fresh + mov(r(3651), 0x0712),
        "65.CNF027": all_fresh + mov(r(3630), 0),
    }


def check_bus(before, after):
    """Slots 10..17 go out of use. All destinations remain via slots 8 and 9."""
    if (before["workerCount"] != 12 or before["romTableCount"] != 9
            or before["unresolvedPointers"] or before["unexpectedReceiveWriters"]
            or before["descriptorWords"][POLL] != 128):
        raise ValueError("Unexpected r1m communication inventory")
    keep = [row for row in before["receiveRanges"]
            if row["label"] != POLL or row["slot"] < 10]
    expected = dict(before, receiveRanges=keep,
                    descriptorWords={**before["descriptorWords"], POLL: 72})
    if after != expected:
        raise ValueError("Unexpected change to communications or transmit buffers")

    def targets(bus):
        return {(row["label"], row["start"], row["count"]) for row in bus["receiveRanges"]}

    if targets(before) != targets(after):
        raise ValueError("Lost a read destination")


def prepare(pdw, skm):
    raw = checked(pdw, PDW)
    panel = checked(skm, SKM)
    old, codes = indexed(raw)
    removed = long_cycle_overrides()
    candidate, stats = remove_reviewed_networks(raw, removed)
    new, kept = indexed(candidate)
    if (stats["candidateSHA256"] != CANDIDATE
            or (len(kept), stats["usedWords"], stats["freeWords"]) != (2671, 20122, 101)
            or list(kept.items()) != [(k, v) for k, v in codes.items() if k not in removed]):
        raise ValueError("Unexpected r1q content, memory usage or network order")
    before = bus_audit(codes, old["records"], include_sources=True)
    after = bus_audit(kept, new["records"], include_sources=True)
    check_bus(before, after)

    # Prevent silently slowing down a value needed by a known consumer.
    rows = poll_rows(new["records"], 4)
    aux_words = {f"D{rows[i][4]}" for i in AUX}
    if len(aux_words) != 10 or any(rows[i][1:4] != (1, 1, 13) for i in AUX):
        raise ValueError("Expected ten single-word D reads")
    old_reads, old_writes = dependencies(codes, before)
    reads, writes = dependencies(kept, after)
    # The live table loses eight 7-word descriptors. The boot copies stay.
    for i in range(3722, 3778):
        if old_reads.pop(f"R{i}", None) != {POLL}:
            raise ValueError("Unexpected reader of the long descriptor table")
    for original, actual in ((old_reads, reads), (old_writes, writes)):
        if {key: refs - removed.keys() for key, refs in original.items()} != actual:
            raise ValueError("Unexpected change to register dependencies")
    hmi, _ = hmi_references(panel)
    if any(aux_words.intersection(refs) for refs in (reads, hmi, opc_words())):
        raise ValueError("A rotated sample is used by the ladder, panel or OPC map")
    if (writes.get("R3651") != {"65.CNF002", "65.CNF025"}
            or writes.get("R3630") != {"65.CNF021", "65.CNF023", "65.CNF024"}):
        raise ValueError("Unexpected count or pair selection writer")
    if pdw.read_bytes() != raw or skm.read_bytes() != panel:
        raise ValueError("Input changed during preparation")

    # The legacy removal helper counts a different set of comments. Use the
    # same complete inventory as the r1m audit and omit its CL50-specific flags.
    return candidate, dict(sourceSHA256=PDW, hmiSHA256=SKM, candidateSHA256=CANDIDATE,
                           candidateBytes=len(candidate), removedNetworks=list(removed),
                           retainedNetworks=len(kept), usedWords=stats["usedWords"],
                           freeWords=stats["freeWords"],
                           tablesAndDataPreserved=stats["tablesAndDataPreserved"],
                           modbusWorkers=after["workerCount"], readsPerPass=10,
                           nativeCompileObserved=False, hardwareObserved=False)


if __name__ == "__main__":
    offline_cli(prepare, __doc__)

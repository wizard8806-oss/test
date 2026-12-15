"""Offline r1p experiment from the pinned r1m/r1l inputs. Never a download target."""
import hashlib

from audit_oshsky_r1m import aligned_mentions, audit, dependencies, indexed
from audit_oshsky_remote_writers import bus_audit
from build_cascade_r10 import bit, mov, r
from build_oshsky_cascade_r3 import assemble, network_inventory, u16
from build_oshsky_without_cl50 import remove_reviewed_networks
from prepare_oshsky_r1n import offline_cli, prepare as prepare_r1n

CANDIDATE = "93c04f1d799ce24ac4376bae71522fe0ed5e67db71bde28f39cf2b36b738357d"
RELAYS = (1810, 1811, 1812, 1807, 1808)
RETIRED = {"R2671"} | {f"M{n}" for n in RELAYS}
FIELD = "96.AR143"


def plan():
    boot, capture = bit("ORG", 1924), bit("ORG", 1894)
    remove = {"96.L052 | BOOT_R2671#1": boot + mov(r(2671), 0)}
    for label, relay in zip((9, 10, 12, 13, 14), sorted(RELAYS)):
        remove[f"96.L{label:03d} | BOOT_{relay}#1"] = boot + bit("RST", relay)
    # Keep writing *every* historical field on capture. Otherwise a valid
    # record could contain flags left over from a previous event or program.
    keep = {}
    for i, relay in enumerate(RELAYS):
        keep[f"96.AR{148+2*i}"] = capture + mov(r(3597+i), 0)
        remove[f"96.AR{149+2*i}"] = capture + bit("AND", relay) + mov(r(3597+i), 1)
    before = capture + mov(r(3594), r(2671), False)
    after = capture + mov(r(3594), 0)
    return remove, keep, before, after


def check_references(codes, bus, kept, removed):
    reads, writes = dependencies(codes, bus)
    new_reads, new_writes = dependencies(kept, bus)
    if set(writes) - set(new_writes) != RETIRED or RETIRED & new_reads.keys():
        raise ValueError("Unexpected reader or writer of retired storage")
    if aligned_mentions(kept, set(), RETIRED):
        raise ValueError("Old operand still present")
    for old, new in ((reads, new_reads), (writes, new_writes)):
        for addr in old.keys() | new.keys():
            expected = old.get(addr, set()) - removed.keys()
            if old is reads and addr == "R2671":
                expected.discard(FIELD)
            if expected != new.get(addr, set()):
                raise ValueError("Unexpected dependency at " + addr)


def prepare(pdw, skm):
    raw, base = prepare_r1n(pdw, skm)
    group = audit(pdw, skm)["groups"]["port2Capture"]
    if (group["networks"] != 19 or group["words"] != 72
            or any(group[k] for k in ("otherReaders", "otherWriters", "hmi",
                                      "opc", "otherAlignedMentions"))):
        raise ValueError("Recheck the former Port 2 capture group")
    original, codes = indexed(raw)
    removed, zeros, before, after = plan()
    for key, body in {**removed, **zeros, FIELD: before}.items():
        if codes.get(key) != body:
            raise ValueError("Unexpected body of " + key)
    partial, report = remove_reviewed_networks(raw, removed)
    candidate = assemble(partial, *network_inventory(partial), {FIELD: after}, {})[0]
    rebuilt, kept = indexed(candidate)
    expected = [(k, after if k == FIELD else v) for k, v in codes.items() if k not in removed]
    if list(kept.items()) != expected or rebuilt["records"] != indexed(partial)[0]["records"]:
        raise ValueError("Unexpected change of networks, order or project records")
    if (rebuilt["payload"], rebuilt["key"]) != (original["payload"], original["key"]):
        raise ValueError("Data frame changed")
    size = (len(kept), u16(rebuilt["image"], 262), u16(rebuilt["image"], 264))
    if size != (2638, 19966, 257) or report["removedWords"] != 39:
        raise ValueError("Unexpected r1p size")
    bus = bus_audit(codes, original["records"], include_sources=True)
    if bus != bus_audit(kept, rebuilt["records"], include_sources=True) or bus["unresolvedPointers"]:
        raise ValueError("Modbus buffers or workers differ")
    check_references(codes, bus, kept, removed)
    if hashlib.sha256(candidate).hexdigest() != CANDIDATE:
        raise ValueError("Unexpected r1p container")
    return candidate, dict(sourceSHA256=base["sourceSHA256"], hmiSHA256=base["hmiSHA256"],
                           baselineR1nSHA256=base["candidateSHA256"], candidateSHA256=CANDIDATE,
                           candidateBytes=len(candidate), removedFromR1n=sorted(removed),
                           replacedFromR1n=FIELD, removedWordsFromR1n=report["removedWords"],
                           remainingNetworks=size[0], usedWords=size[1], freeWords=size[2],
                           modbusWorkers=bus["workerCount"], tablesAndDataPreserved=report["tablesAndDataPreserved"],
                           offlineOnly=True, nativeCompileObserved=False, hardwareObserved=False)


if __name__ == "__main__":
    offline_cli(prepare, __doc__)

"""Build or compare a separate offline Oshsky r1n candidate. No PLC I/O."""
import argparse
import hashlib
import json
from pathlib import Path

from audit_oshsky_r1m import PDW, SKM, audit, checked, dependencies, indexed, short
from audit_oshsky_remote_writers import bus_audit
from build_oshsky_cascade_r3 import u16
from build_oshsky_without_cl50 import remove_reviewed_networks

CANDIDATE = "5d8f62b5d4789a19316cd750d09b7c3c60fbff398fe9de8704e0ce6b74ef82c5"
GROUPS = {"orphanBoot": (7, 14), "oldManual": (17, 133)}


def selection(codes, review):
    """Pin both 70.05 labels separately. Never delete by numeric range."""
    names = {"70.09 | ANY_MAN_PUMP_RUN#1"}
    for i, relay in ((6, 1804), (7, 1805), (8, 1806), (11, 1809),
                     (15, 1813), (16, 1814), (41, 1870)):
        names.add(f"96.L{i:03d} | BOOT_{relay}#1")
    for pump, label in enumerate(("05", "05", "07", "08"), 1):
        names.update({
            f"70.{label} SELECT_PUMP{pump}#1",
            f"70.{39+pump} | MAN_FREQ{pump}_VALID#1",
            f"70.{43+pump} | MODBUS_FREQ_P{pump}#1",
            f"65.M{115+10*pump} | MAN_FREQ_STORE_{pump}#1",
        })
    selected = {k: v for k, v in codes.items() if k in names}
    if set(selected) != names or len(selected) != 24:
        raise ValueError("Expected all 24 reviewed labels")
    for name, (count, words) in GROUPS.items():
        group = review["groups"][name]
        members = [k for k in selected if short(k) in group["ids"]]
        if (len(members) != count or sorted(map(short, members)) != group["ids"]
                or sum(len(codes[k]) for k in members) != 2 * words
                or any(group[x] for x in ("otherReaders", "otherWriters", "hmi",
                                          "opc", "otherAlignedMentions"))):
            raise ValueError("Check references and size of " + name)
    return selected


def compare_saved(expected, actual):
    """A fresh native save can change the container key. Check decoded contents."""
    a, before = indexed(expected)
    b, after = indexed(actual)
    if list(before.items()) != list(after.items()):
        raise ValueError("Saved networks, order or bodies changed")
    # Both native frames use the same repeating key. A fresh key changes
    # the stored bytes of the second frame even with identical table data.
    def data_image(part):
        key = part["key"]
        return bytes(v ^ key[i % len(key)] for i, v in enumerate(part["payload"]))

    if a["image"] != b["image"] or data_image(a) != data_image(b):
        raise ValueError("Decoded program, settings or data image changed")
    if a["records"] != b["records"]:
        raise ValueError("Saved project records differ; inspect separately before use")
    if (expected[:a["first"] + 4] != actual[:b["first"] + 4]
            or expected[a["checksum"] + 2:] != actual[b["checksum"] + 2:]):
        raise ValueError("Saved outer project metadata changed")
    return hashlib.sha256(actual).hexdigest()


def prepare(pdw, skm):
    raw = checked(pdw, PDW)
    review = audit(pdw, skm)
    original, codes = indexed(raw)
    removed = selection(codes, review)
    candidate, report = remove_reviewed_networks(raw, removed)
    rebuilt, kept = indexed(candidate)
    if list(kept.items()) != [(k, v) for k, v in codes.items() if k not in removed]:
        raise ValueError("Retained code or order changed")
    if (len(kept), u16(rebuilt["image"], 262), u16(rebuilt["image"], 264)) != (2649, 20005, 218):
        raise ValueError("Unexpected program size")
    if report["candidateSHA256"] != CANDIDATE:
        raise ValueError("Different r1n container")
    old_bus = bus_audit(codes, original["records"], include_sources=True)
    new_bus = bus_audit(kept, rebuilt["records"], include_sources=True)
    if old_bus != new_bus or old_bus["unresolvedPointers"]:
        raise ValueError("Modbus buffers or workers differ")
    old_read, old_write = dependencies(codes, old_bus)
    new_read, new_write = dependencies(kept, new_bus)
    lost = set(old_write) - set(new_write)
    planned = set().union(*(review["groups"][k]["destinations"] for k in GROUPS))
    if lost != planned or lost & new_read.keys():
        raise ValueError("Unexpected missing writer or retained reader")
    for old, new in ((old_read, new_read), (old_write, new_write)):
        for addr in old.keys() | new.keys():
            if old.get(addr, set()) - removed.keys() != new.get(addr, set()):
                raise ValueError("Read/write dependency changed at " + addr)
    if checked(pdw, PDW) != raw or not checked(skm, SKM):
        raise ValueError("Input changed")
    # Count the native 0.45 comment separately, unlike the common two-digit reader.
    return candidate, dict(sourceSHA256=PDW, hmiSHA256=SKM, candidateSHA256=CANDIDATE,
                           candidateBytes=len(candidate), removedNetworks=len(removed),
                           removedWords=report["removedWords"], remainingNetworks=len(kept),
                           usedWords=report["usedWords"], freeWords=report["freeWords"],
                           tablesAndDataPreserved=report["tablesAndDataPreserved"],
                           modbusWorkers=new_bus["workerCount"], retainedBodiesExact=True,
                           nativeCompileObserved=False, hardwareObserved=False)


def offline_cli(build, description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("pdw", type=Path, help="Unchanged saved r1m")
    parser.add_argument("skm", type=Path, help="Unchanged HMI r1l")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path, help="New private offline PDW, never overwrite")
    mode.add_argument("--verify-saved", type=Path, help="Compare a WinProLadder Save As")
    args = parser.parse_args()
    file = args.out or args.verify_saved
    if file.suffix.lower() != ".pdw" or file.is_symlink() or file.resolve() in {
            args.pdw.resolve(), args.skm.resolve()}:
        parser.error("Use a distinct .pdw path")
    candidate, report = build(args.pdw, args.skm)
    if args.out:
        with file.open("xb") as output:
            output.write(candidate)
    compared = file.read_bytes()
    report["comparedSHA256"] = compare_saved(candidate, compared)
    if compared != file.read_bytes():
        raise ValueError("File changed while comparing")
    print(json.dumps(report, indent=2, sort_keys=True))


def main():
    offline_cli(prepare, __doc__)


if __name__ == "__main__":
    main()

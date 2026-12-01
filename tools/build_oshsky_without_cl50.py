"""Remove the reviewed external Port2 worker from an offline Oshsky reset r1.

The shared panel alarm, generation, mute and sound-capture networks remain.
This intermediate candidate does not yet implement remote Start/Stop.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct

from build_oshsky_cascade_r3 import network_inventory, u16, word_sum, pack_record

SOURCE_SHA = "021459eccf1987c7d1cc88928cbdfdc79ab7592bd817e00e34f0834b06c5ef8c"


def build(raw):
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA:
        raise ValueError("Use the reviewed saved Oshsky selective-reset r1")
    part, rows, codes, bounds = network_inventory(raw)
    removed = {
        key: body for key, body in codes.items()
        if re.match(r"^96\.L(074|075|13[6-9]|14[0-9]|1[5-7][0-9]|18[0-7]) \|", key)
    }
    if len(removed) != 54 or sum(map(len, removed.values())) != 930:
        raise ValueError("Reviewed external worker or Port2 initialization differs")
    return remove_reviewed_networks(raw, removed)


def remove_reviewed_networks(raw, removed):
    """Relocate an explicitly reviewed set while preserving every other network."""
    part, rows, codes, bounds = network_inventory(raw)
    if not removed or any(key not in codes or codes[key] != body for key, body in removed.items()):
        raise ValueError("Reviewed network identities or code differ")
    removed_bytes = sum(map(len, removed.values()))
    if removed_bytes % 2:
        raise ValueError("Unaligned native network removal")
    removed_words = removed_bytes // 2
    spans = sorted(bounds[key] for key in removed)

    def shifted(pc):
        return pc - sum(end - start for start, end in spans if end <= pc)

    def deleted(pc):
        return any(start <= pc < end for start, end in spans)

    image = part["image"]
    result = bytearray()
    cursor = 0
    for start, end in spans:
        result.extend(image[cursor:start])
        cursor = end
    result.extend(image[cursor:])
    result.extend(b"\xff" * removed_bytes)
    struct.pack_into("<HH", result, 262, u16(image, 262) - removed_words, u16(image, 264) + removed_words)
    for at in (268, 270):
        struct.pack_into("<H", result, at, shifted(u16(image, at)))
    header_sum = u16(image, 200) + word_sum(result[256:512]) - word_sum(image[256:512])
    struct.pack_into("<H", result, 200, header_sum & 65535)
    struct.pack_into("<H", result, 202, word_sum(result[512:u16(result, 270)]))
    encoded = bytes(value ^ part["key"][index % 1280] for index, value in enumerate(result))
    final = bytearray(raw[:part["first"] + 4])
    final.extend(encoded)
    final.extend(raw[part["second"]:part["checksum"]])
    final.extend(struct.pack("<H", (sum(encoded) + sum(part["payload"])) & 65535))
    for kind, body, record in part["records"]:
        if kind in (0x1001, 0x1002) and len(body) >= 4:
            if pack_record(kind, body) != record:
                raise ValueError("Original metadata checksum differs")
            pc = u16(body, 0)
            if deleted(pc):
                continue
            record = pack_record(kind, struct.pack("<H", shifted(pc)) + body[2:])
        final.extend(record)
    final = bytes(final)
    actual, after_rows, after, _ = network_inventory(final)
    expected = {key: body for key, body in codes.items() if key not in removed}
    if after != expected or len(after_rows) != len(rows) - len(removed):
        raise ValueError("Unreviewed network change or missing source network")
    unchanged = lambda frame: [record for kind, _, record in frame["records"]
                               if kind not in (0x1001, 0x1002)]
    if (actual["image"] != bytes(result) or actual["payload"] != part["payload"]
            or unchanged(actual) != unchanged(part)):
        raise ValueError("Native round trip, settings or data preservation failed")
    return final, {
        "sourceSHA256": hashlib.sha256(raw).hexdigest(),
        "candidateSHA256": hashlib.sha256(final).hexdigest(),
        "removedNetworks": list(removed),
        "unchangedNetworks": len(expected),
        "removedWords": removed_words,
        "usedWords": u16(actual["image"], 262),
        "freeWords": u16(actual["image"], 264),
        "tablesAndDataPreserved": True,
        "nativeF8Observed": False,
        "hardwareObserved": False,
        "remoteCommandsImplemented": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    if (len({p.resolve() for p in (args.source, args.output, args.report)}) != 3
            or any(p.exists() or p.is_symlink() for p in (args.output, args.report))):
        parser.error("Use distinct source and new output/report paths")
    original = args.source.read_bytes()
    candidate, report = build(original)
    if args.source.read_bytes() != original:
        raise ValueError("Source changed during build")
    with args.output.open("xb") as output:
        output.write(candidate)
    with args.report.open("x", encoding="utf8") as output:
        json.dump(report, output, ensure_ascii=False, indent=2)
        output.write("\n")
    print(report["usedWords"], report["freeWords"], report["candidateSHA256"])


if __name__ == "__main__":
    main()

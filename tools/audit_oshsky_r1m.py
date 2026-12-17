"""Read the saved Oshsky r1m only. Find references, not a deletion list.

No editor, PLC connection, download, code generation or native dump. The
external map is a frozen MasterOPC inventory, not evidence of live readers.
"""
import argparse
import csv
import hashlib
import io
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from audit_oshsky_remote_writers import bus_audit, decode, writes
from build_oshsky_cascade_r3 import network_inventory, u16

PDW = "e8d350a60f996efb409b6b8e133abf9c1f8d5406a850bc501a2ac806b527a90c"
BINDINGS = (Path(__file__).resolve().parents[1] /
            "docs/reports/assets/oshsky-antenna-50684ff/replay/bindings.csv")
BINDINGS_SHA = "4d9101e711598f2a31dbbd1e9016c3257742ac720324b524ec1cdc78bff4c2a5"
SKM = "835156ec52e11e4c1ab0cc2df9ddfe9294b39b2c5ec4efde3cafbb4158065fca"


def checked(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Different source, check revision and SHA-256: " + path.name)
    return data


def opc_words():
    raw = BINDINGS.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != BINDINGS_SHA:
        raise ValueError("Unexpected bindings.csv revision")
    result = {}
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
        for offset in range(int(row["words"])):
            result["R" + str(int(row["pdu"]) + offset)] = row["item"]
    return result


def word_name(code):
    for base, end, first, family in (
        (0xA00, 0x2800, 0, "R"), (0x2800, 0x4000, 5000, "R"),
        (0x4000, 0x6000, 0, "D"), (0x390, 0x590, 0, "T"),
        (0x296, 0x2A0, 4043, "R"),
    ):
        if base <= code < end and code % 2 == 0:
            return family + str(first + (code - base) // 2)
    raise ValueError("Unknown word " + hex(code))


def bit_name(code):
    for base, family in ((0x810, "M"), (0x200, "T"), (0x100, "Y"), (0, "X")):
        if code >= base:
            return family + str(code - base)
    raise ValueError("Unknown bit")


def words(start, count=1):
    return {word_name(start + 2*i) for i in range(count)}


def inputs(ins, descriptor_words=None):
    """May-read operands. Constants, instruction flags and address types differ."""
    op, a = ins["opcode"], ins["args"]
    if op == 0x6400:  # stack, not a T contact
        return set()
    if op >> 12 in (4, 5, 6, 7, 8, 9, 10, 11):
        return {bit_name(op & 4095)}
    if op == 0xf4ce:
        return words(a[0], a[2] + 1)
    if op == 0xf4ad:
        return words(a[1], 2)
    if op == 0xf46b:
        return words(a[2], 2) | words(a[4], 2)
    if op == 0xf663:
        return words(a[2], 2)
    if op == 0xf47f:
        return words(a[1]) | words(a[2])
    if op == 0xf67f:
        return words(a[1])
    if op in (0xf462, 0xf464):
        return words(a[0]) | words(a[1])
    if op == 0xf4ac and a[0] == 0x097b:
        # SP_APPLY_FLAGS reads WM968, as in prepare_setpoint_feedback_01.
        return {"M" + str(n) for n in range(968, 984)}
    if op in (0xf4ac, 0xf662, 0xf664, 0xf666, 0xf668, 0xf66a, 0xf6c6, 0xf096):
        return words(a[0])
    if op == 0xf517:
        return words(a[1], 8) | words(a[2]) | words(a[3], 7) | words(a[4], 7)
    if op == 0xf31b:
        if not descriptor_words:
            raise ValueError("Unresolved FUN150 descriptor")
        return words(a[0], descriptor_words) | words(a[1], 8)
    if op in (0xf5ac, 0xfd81) or op >> 12 in (0, 1, 12, 14):
        return set()
    raise ValueError("Unreviewed sources " + hex(op))


def dependencies(codes, bus):
    readers, writers = defaultdict(set), defaultdict(set)
    for key, code in codes.items():
        instructions = decode(code)
        for ins in instructions:
            for target in inputs(ins, bus["descriptorWords"].get(key)):
                readers[target].add(key)
        for effect in writes(instructions):
            start = effect["start"]
            targets = ({bit_name(start)} if effect["kind"] == "bit"
                       else words(start, effect["count"]))
            for target in targets:
                writers[target].add(key)
    for name, table in (("transmitRanges", readers), ("receiveRanges", writers)):
        for span in bus[name]:
            for target in words(span["start"], span["count"]):
                table[target].add(span["label"])
    return dict(readers), dict(writers)


def short(key):
    return key.split()[0]


def stats(codes, keys):
    return {"networks": len(keys), "words": sum(len(codes[k]) // 2 for k in keys)}


def family(key):
    name = short(key)
    if name == "0.45":
        return "60"
    if name.startswith(("95.SD", "95.SR")):
        return "95.SD+SR"
    if name.startswith("96.AR"):
        return "96.AR"
    return re.match(r"\d+\.[A-Z_]*", name)[0].rstrip(".")


def repeated(codes):
    by_body = defaultdict(list)
    for key, body in codes.items():
        by_body[body].append(short(key))
    return [{"networks": keys, "wordsPerNetwork": len(body) // 2}
            for body, keys in by_body.items() if len(keys) > 1]


def reverse(mapping):
    result = defaultdict(set)
    for address, keys in mapping.items():
        for key in keys:
            result[key].add(address)
    return result


def refs(keys):
    return sorted(map(short, keys))


def register_sort(name):
    return name[0], int(name[1:])


def indexed(raw):
    part, _, codes, bounds = network_inventory(raw)
    # The common inventory only takes labels with two leading digits. In both
    # revisions a native "0.45" lies inside 60.44. Keep its exact original ID.
    tagged = {u16(b, 0): b[4:].decode("cp1251").strip()
              for kind, b, _ in part["records"] if kind == 0x1002}
    names = {start: key for key, (start, _) in bounds.items()}
    missing = set(tagged) - names.keys()
    if len(missing) != 1 or tagged[next(iter(missing))] != "0.45 | ROT_THIRD_COMPARE_P4":
        raise ValueError("Unreviewed native label")
    at, = missing
    names[at] = tagged[at] + "#1"
    starts = sorted(names)
    image = part["image"]
    end = u16(image, 270) - 2
    split = {names[a]: image[a:b] for a, b in zip(starts, starts[1:] + [end])}
    if (len(split) != len(tagged) or b"".join(split.values()) != b"".join(codes.values())
            or end - 512 != u16(image, 262)*2 or image[end:end+2] != b"\xff\xff"):
        raise ValueError("Program coverage differs")
    return part, split


def hmi_references(data):
    """Count possible mentions conservatively, including text and packed batches."""
    from build_native_merge_r16 import macro_mirrors
    from build_oshsky_selective_hmi import record
    from build_oshsky_sound_transfer import address
    from skm_alarm_catalog import qs

    first, second = macro_mirrors(data)
    if first != second:
        raise ValueError("Macro mirrors differ")
    # The SKM contains big-endian UTF-16 strings at both byte alignments.
    tokens = {m[0].decode("utf-16-be") for m in re.finditer(
        rb"(?<!\x00[A-Za-z0-9_])\x00[MRDTXY](?:\x00[0-9]){1,5}(?!\x00[0-9])", data)}
    batches = {}
    for offset in (0, 1):
        text = data[offset:].decode("utf-16-be", errors="ignore")
        for name, size, start in re.findall(
                r"([a-zA-Z0-9_]+)#Batch 16-Bit Unsigned Int#(\d+)#R#R#(\d+)#", text):
            base, length = int(start), int(size)
            native = qs(name) + qs("Batch 16-Bit Unsigned Int") + qs(size) + qs("R")
            if length % 2 or data.count(native + address("R", base)) != 1:
                raise ValueError("Unexpected HMI batch " + name)
            batches[name] = (base, length // 2)
            tokens.update("R" + str(n) for n in range(base, base + length // 2))
    if len(batches) != 9:
        raise ValueError("HMI batch count differs")
    # Distinguish actual object bindings from a text mention.
    panel = {}
    for n in (62137, 62139, 62141, 62143, 62171):
        name = "ND" + str(n)
        values = record(data, 23, name)[4]
        cell, = [v for v in values if v and re.fullmatch(r"R\d+", v)]
        if f"{cell}#1#6#1#{cell[1:]}#R#1#" not in values:
            raise ValueError("Unpaired screen binding")
        panel[name] = cell
    frames = {}
    for base in (3240, 3320, 3400, 3480):
        frames["R" + str(base)] = sum(
            qs(f"R{n}#1#6#1#{n}#R#1#") in data for n in range(base, base + 76))
    return tokens, {"batches": batches, "screen23": panel, "frameBindings": frames}


def overwritten(codes, readers, writers):
    """Restricted straight-line proof, not control flow or interscan equivalence."""
    order = {k: i for i, k in enumerate(codes)}
    hits = []
    for dst, producers in writers.items():
        users = readers.get(dst, set())
        events = sorted(producers | users, key=order.get)
        for a, b in zip(events, events[1:]):
            if a not in producers or b not in producers or b in users:
                continue
            x, y = decode(codes[a]), decode(codes[b])
            # Single, direct assignments only. A gated network may include
            # multiple writes. Never treat the entire network as disposable.
            if (x[-1]["opcode"] != 0xf5ac and x[-1]["opcode"] >> 12 != 0
                    or any(i["opcode"] not in (0x4f94, 0xf67f) for i in x[:-1])):
                continue
            if (len(y) == 2 and y[0]["opcode"] == 0x4fe8
                    and (y[1]["opcode"] in (0xf5ac, 0xf4ac) or y[1]["opcode"] >> 12 == 0)):
                reason = "unconditional"
            elif (len(x) == 2 and len(y) > 2 and x[0]["opcode"] == y[0]["opcode"] == 0x4f94
                  and all(i["opcode"] >> 12 == 10 for i in y[1:-1])
                  and (x[-1]["opcode"], x[-1]["args"]) == (y[-1]["opcode"], y[-1]["args"])):
                reason = "sameBootOr"
            else:
                continue
            hits.append({"target": dst, "first": short(a), "beforeRead": short(b),
                         "words": len(codes[a]) // 2, "reason": reason})
    return sorted(hits, key=lambda h: h["first"])


REVIEW = {
    "orphanBoot": "Проверить первым · начальный сброс",
    "oldManual": "Проверить первым · старые расчёты ручного режима",
    "port2Capture": "После проверки полевой диагностики · сирена",
    "pidReview": "Отдельная проверка · ПИД",
    "port2StillMapped": "Сохранить · есть внешние привязки в группе",
    "manualStillMapped": "Сохранить · показания панели",
    "driveStillMapped": "Сохранить · массив панели",
    "operatorMirrors": "Проверить старые карты · копии показаний",
    "flagsReviewOnly": "Сохранить до проверки · признаки состояния",
    "internalPiStatus": "Сохранить до проверки · диагностика ПИ",
}


def group_report(codes, old, readers, writers, hmi, opc, listing=None):
    # IDs are the labels actually found in this revision. Two 70.05 records
    # in the old selector have different destinations, so never index by ID.
    groups = {
        "orphanBoot": "96.L006 96.L007 96.L008 96.L011 96.L015 96.L016 96.L041",
        "oldManual": ("70.05 70.07 70.08 70.09 70.40 70.41 70.42 70.43 70.44 70.45 "
                      "70.46 70.47 65.M125 65.M135 65.M145 65.M155"),
        "port2Capture": ("96.L009 96.L010 96.L012 96.L013 96.L014 96.L052 "
                         "96.AR022 96.AR143 96.AR144 96.AR148 96.AR149 96.AR150 "
                         "96.AR151 96.AR152 96.AR153 96.AR154 96.AR155 96.AR156 96.AR157"),
        "pidReview": "40.01 40.02 40.03 40.04 40.05 40.06",
        "port2StillMapped": ("96.L042 96.L043 96.L044 96.L045 96.L046 96.L047 "
                             "96.L048 96.L049 96.L050 96.L051 96.L076 96.AR133"),
        "manualStillMapped": "65.M034 65.M035 65.M036 65.M037 65.M124 65.M134 65.M144 65.M154",
        "driveStillMapped": "65.CNF053 65.CNF060 65.CNF067 65.CNF074",
        "operatorMirrors": ("60.RT088 60.RT089 60.RT090 60.RT091 60.RT092 60.RT094 60.RT095 "
                            "65.C114 65.C115 95.092 95.104 95.105 95.S072 95.S073"),
        "flagsReviewOnly": ("60.78 60.79 60.80 60.81 60.83 65.C111 65.C113 95.A004 "
                            "95.M006 95.M018 95.M030"),
        "internalPiStatus": "65.K18 65.K47B 65.K54 65.K60 65.K69 65.K70 65.K71",
    }
    targets = reverse(writers)
    result, seen = {}, set()
    for name, ids in groups.items():
        keys = {k for k in codes if short(k) in ids.split()}
        if keys & seen or set(refs(keys)) != set(ids.split()):
            raise ValueError("Unexpected network identities " + name)
        seen.update(keys)
        destinations = set().union(*(targets[k] for k in keys))
        outside = set().union(*(readers.get(t, set()) for t in destinations)) - keys
        others = set().union(*(writers[t] for t in destinations)) - keys
        if listing is not None:
            for k in sorted(keys, key=lambda k: (short(k), k)):
                addrs = targets[k]
                users = set().union(*(readers.get(t, set()) for t in addrs))
                listing.append([
                    REVIEW[name], short(k), ", ".join(sorted(addrs, key=register_sort)),
                    len(codes[k]) // 2, "Да" if old.get(k) == codes[k] else "Нет",
                    ", ".join(refs(users & keys)), ", ".join(refs(users - keys)),
                    ", ".join(sorted(addrs & hmi)), ", ".join(sorted(addrs & opc.keys()))])
        result[name] = dict(
            **stats(codes, keys), inherited=sum(old.get(k) == codes[k] for k in keys),
            ids=refs(keys), destinations=sorted(destinations, key=register_sort),
            otherAlignedMentions=aligned_mentions(codes, keys, destinations),
            otherReaders=refs(outside), otherWriters=refs(others),
            hmi=sorted(destinations & hmi), opc=sorted(destinations & opc.keys()))
    return result


def aligned_mentions(codes, keys, destinations):
    """Secondary search, independent of opcode lengths. Does not expand copies."""
    from struct import iter_unpack

    values = {x for k, v in codes.items() if k not in keys for x, in iter_unpack(">H", v)}
    contacts = {x & 4095 for x in values if x < 0xd000}
    hits = set()
    for dst in destinations:
        n = int(dst[1:])
        if dst.startswith("M"):
            if 0x810 + n in contacts:
                hits.add(dst)
        elif dst.startswith(("R", "D")):
            if (0xa00 if dst.startswith("R") else 0x4000) + 2*n in values:
                hits.add(dst)
        else:
            raise ValueError("Unreviewed group output " + dst)
    return sorted(hits)


def check_poll_tail(readers, writers, hmi, opc):
    """WinProLadder Simulation reproduced CNF020's eighth word after slot 17."""
    if writers.get("R3778") != {"65.CNF020"} or writers.get("R3779"):
        raise ValueError("Unexpected writer after the R3650 poll table")
    for name in ("R3778", "R3779"):
        if readers.get(name) or name in hmi or name in opc:
            raise ValueError(f"Review consumer of {name} before accepting the poll table")


def audit(pdw, skm, listing=None):
    raw, panel = checked(pdw, PDW), checked(skm, SKM)
    part, codes = indexed(raw)
    previous = Path(__file__).resolve().parents[1] / "source/plc/station_MC_CM55_900G_04.pdw"
    _, old = indexed(checked(previous, "a25f9b5d2fe006bcb039896bae3989569b08e1b1adc4b503a755bfd5e3b22993"))
    hmi, evidence = hmi_references(panel)
    opc = opc_words()
    bus = bus_audit(codes, part["records"], include_sources=True)
    readers, writers = dependencies(codes, bus)
    check_poll_tail(readers, writers, hmi, opc)
    groups = group_report(codes, old, readers, writers, hmi, opc, listing)
    divisions = defaultdict(list)
    for key in codes:
        divisions[family(key)].append(key)
    program = stats(codes, codes)
    used = u16(part["image"], 262)
    # SECT header, then a single contact before the first numbered network.
    if (part["image"][512:542] != b"\xf0\x7f\x0c-SECT:10_PRESSURE:\r\n\r\n\r\n\0_\xeb"
            or used - program["words"] != 15):
        raise ValueError("Unreviewed program prefix")
    program.update(headerAndLeadWords=15, used=used, free=u16(part["image"], 264),
                   instructions=sum(len(decode(b)) for b in codes.values()),
                   unchangedFrom04=stats(codes, [k for k in codes if codes[k] == old.get(k)]))
    # Intersections with the reviewed isolated builds, not an assertion about
    # every possible custom test implementation.
    markers = {
        "names": refs([k for k in codes if re.search(
            r"TEST_ONLY|SIMULATOR|BENCH_|65\.CRT|65\.CSTEST", k, re.I)]),
        "R3839writers": refs(writers.get("R3839", [])),
        "benchIdOperands": refs([k for k, v in codes.items() if any(
            21570 <= a <= 21575 for i in decode(v) for a in i["args"])]),
        "oldCl50Worker": refs([k for k in codes if re.match(
            r"96\.L(05[6-9]|06\d|07[0-5]|13[6-9]|14\d|15\d|16\d|17\d|18[0-7]) ", k)]),
    }
    if pdw.read_bytes() != raw or skm.read_bytes() != panel:
        raise ValueError("Source changed during review")
    return {
        "scope": "saved files and static references only",
        "pdwSha256": PDW, "skmSha256": SKM, "bindingsLfSha256": BINDINGS_SHA,
        "program": program, "hmi": evidence, "opcItems": len(set(opc.values())),
        "opcWords": len(opc), "markers": markers,
        "modbus": {"tables": bus["romTableCount"], "workers": bus["workerCount"],
                   "receiveRanges": len(bus["receiveRanges"]),
                   "transmitRanges": len(bus["transmitRanges"]),
                   "unresolvedPointers": bus["unresolvedPointers"]},
        "areas": {k: stats(codes, v) for k, v in divisions.items()},
        "groups": groups, "duplicateBodies": repeated(codes),
        "overwrittenBeforeRead": overwritten(codes, readers, writers),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdw", type=Path)
    parser.add_argument("skm", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", type=Path, help="Compare with saved audit JSON")
    mode.add_argument("--csv", action="store_true", help="Print reviewed groups in CSV")
    args = parser.parse_args()
    listing = [] if args.csv else None
    result = json.dumps(audit(args.pdw, args.skm, listing), indent=2, sort_keys=True)
    if args.csv:
        sys.stdout.reconfigure(encoding="utf-8", newline="")
        output = csv.writer(sys.stdout, lineterminator="\n")
        output.writerow(["Оценка", "Сеть", "Выходы сети", "Слов", "Совпадает с 04",
                         "Читают внутри группы", "Читают вне группы", "HMI r1l", "MasterOPC"])
        output.writerows(listing)
    elif args.check:
        if json.loads(result) != json.loads(args.check.read_text(encoding="utf-8")):
            raise SystemExit("Saved audit differs")
        print("PASS: saved r1m + r1l static audit reproduced")
    else:
        print(result)

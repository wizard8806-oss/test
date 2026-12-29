"""Generate private, read-only MasterOPC test inputs. Does not launch anything."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import sys
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build_oshsky_bench_opc import check, encode, plan, preserve_members
from check_oshsky_pressure_pair import FIRST, blocks
from prepare_oshsky_pair_opc import VERSION_TAGS

SOURCE = "82502a187237c71ed07c7e4817dbacb16f4ed1fcc903bcd83248b4136344b272"
PORT = "46020"
PERIODS = (10, 3)
INTERVALS = (100, 400)
CASES = {"one": [2840], "four": list(range(720, 724)),
         "cross": [720, 721, 722, 723, 2669], "counter": list(range(2840, 2857)),
         "adjacent": [2329, 2360]}
# R2328 is a toggling bit, not a freshness counter. Its only role here is
# to give the seventh response a distinct size without a gap in the read.
MASK = FIRST["PressureBreakMask"]
REGROUP = {"V4": (), "mask": (MASK,), "pulse_mask": (2328, MASK)}
COMPACT = "V4_31"


def require(condition):
    if not condition:
        raise ValueError("Unexpected laboratory profile")


def parse(data):
    return json.loads(data.decode("cp1251"), object_pairs_hook=preserve_members)


def tag_specs(case):
    if case in CASES:
        return [(address, "uint16") for address in CASES[case]]
    if case == COMPACT:
        # Only the spans matter to NativeWindow. A two-word value here is
        # a synthetic marker, never a process value or an operator command.
        tags = []
        for start, words in projected_blocks("V4"):
            tags.append((start, "uint32" if words == 2 else "uint16"))
            if words > 2:
                tags.append((start + words - 1, "uint16"))
        require(len(tags) == 31)
        return tags
    require(case in REGROUP)
    tags = [(t["address"], t["device_type"]) for t in plan()["tags"]]
    tags.extend((address, "uint16") for address in (*VERSION_TAGS.values(), *REGROUP[case]))
    return sorted(tags)


def projected_blocks(case):
    """Use the observed V4 boundaries, including the split at 2206.

    A prediction for an isolated profile, never a capture of native scheduling.
    """
    require(case in REGROUP)
    original = blocks({})
    require(len(original) == 18 and original[6] == (2329, 1))
    group = sorted((2329, *REGROUP[case]))
    require(group == list(range(group[0], group[-1] + 1)))
    return original[:6] + ((group[0], len(group)),) + original[7:]


def check_variant(case, repeat, interval):
    require(case in CASES or case in REGROUP or case == COMPACT)
    require(type(repeat) is int and repeat in PERIODS)
    require(repeat == 10 or case in CASES or case == "pulse_mask")
    require(type(interval) is int and interval in INTERVALS)
    # The leading-byte experiment changes only the TCP interval on the four-word template.
    require(interval == 100 or (case == "four" and repeat == 10))


def build(data, case, repeat=10, interval=100):
    check_variant(case, repeat, interval)
    require(hashlib.sha256(data).hexdigest() == SOURCE)
    check(data)
    with ZipFile(io.BytesIO(data)) as archive:
        root = parse(archive.read(archive.namelist()[0]))
        companion = archive.read("file1")
    node = root["node"]
    device = node["device"]
    root["Comment"] = "OFFLINE LAB ONLY - read only - " + case
    node["NameInTree"] = "LateLab"
    require(node["CharacterIntervalTCP"] == "100")
    node["CharacterIntervalTCP"] = str(interval)
    for prefix in ("", "R1", "R2", "R3"):
        node[prefix + "IPPort"] = PORT
    require(device["RepeatConnection"] == "10")
    device.update(RepeatCount="1", ReinitNode="True", RepeatConnection=str(repeat))
    if case == COMPACT:
        # Allow 24 omitted words in a 26-word group but never merge the
        # immediately adjacent 26-word and two-word laboratory requests.
        device.update(MaxCountHoldingsRegisters="26", MaxCountBreakInRegisters="24")
    template, = [t for t in device["tag"] if t["Address"] == "2840"]
    device["tag"] = [dict(template, NameInTree="Test" + str(reg), Address=str(reg),
                          Type=kind, TypeInDevice=kind, UBSDevice="False" if kind == "uint32" else "True")
                     for reg, kind in tag_specs(case)]
    result = io.BytesIO()
    with ZipFile(result, "w") as dst:
        for name, body in (("Late_" + case + ".mbc", encode(root).encode("cp1251")),
                           ("file1", companion)):
            part = ZipInfo(name, (2026, 12, 28, 0, 0, 0))
            part.create_system = 0
            dst.writestr(part, body, compress_type=ZIP_DEFLATED)
    return result.getvalue()


def verify(data, case, repeat=10, interval=100):
    check_variant(case, repeat, interval)
    with ZipFile(io.BytesIO(data)) as archive:
        require(archive.namelist() == ["Late_" + case + ".mbc", "file1"] and not archive.testzip())
        raw = archive.read(archive.namelist()[0])
    text = raw.decode("cp1251")
    require(set(re.findall(r"\b(?:\d+\.){3}\d+\b", text)) == {"127.0.0.1"})
    require(not any(s in text.lower() for s in ("50007", "50008", "readwrite", "codex", "stend")))
    root = parse(raw)
    node = root["node"]
    dev = node["device"]
    for record, fields in [
        (root, "RemoteNode MQTTConnect WebServer OPCUAConnect OPCUAEnable OPCUAHostConnection OPC61850Enable IEC104Connect"),
        (node, "RemoteNode UseReservedChannels R1ChannelEnable R2ChannelEnable R3ChannelEnable ConnectOfSlave ConnectOfServer EnableScript GSMModem IsTransactionID ProtocolIsAscii"),
        (dev, "StartNow EnableScript Retranslation OwnerIpEnable OwnerPhoneEnable"),
    ]:
        require(all(record[k] == "False" for k in fields.split()))
    require(all(node[p + "IPAddress"] == "127.0.0.1" and node[p + "IPPort"] == PORT
                for p in ("", "R1", "R2", "R3")))
    require((node["NameInTree"], node["TypeNode"], node["ModbusOverTCP"],
             node["TimeOutConnection"], node["CharacterIntervalTCP"]) ==
            ("LateLab", "TCP/IP", "True", "10", str(interval)))
    require((dev["Address"], dev["AnswerTimeOut"], dev["RepeatConnection"], dev["RepeatCount"],
             dev["ReinitNode"], dev["RepeatCountForWrite"]) == ("1", "5000", str(repeat), "1", "True", "0"))
    tags = dev["tag"] if isinstance(dev["tag"], list) else [dev["tag"]]
    expected = ("26", "24") if case == COMPACT else ("28", "16")
    require(dev["EnableGroupQ"] == "True")
    require((dev["MaxCountHoldingsRegisters"], dev["MaxCountBreakInRegisters"]) == expected)
    for tag, (reg, kind) in zip(tags, tag_specs(case), strict=True):
        require((tag["NameInTree"], tag["Address"], tag["Access"], tag["Region"],
                 tag["Type"], tag["TypeInDevice"], tag["Enabled"]) ==
                ("Test" + str(reg), str(reg), "ReadOnly", "HOLDING_REGISTERS", kind, kind, "True"))
        require(tag["UBSDevice"] == ("False" if kind == "uint32" else "True"))
        require(all(tag[key] == "False" for key in
                    ("IsWriteRegister", "EnableProgramBeforeTagWrite", "EnableProgramAfterTagRead",
                     "TegCalculation", "WriteCmd6", "ReadAfterWrite")))
    return hashlib.sha256(data).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("reviewed_bench_template", type=Path)
    p.add_argument("new_directory", type=Path)
    p.add_argument("--repeat-seconds", type=int, choices=PERIODS, default=10,
                   help="Change only RepeatConnection on the isolated laboratory device")
    p.add_argument("--leading-zero-ms", type=int, choices=INTERVALS,
                   help="Only the four-word profile, original 10 s reconnect, test TCP interval in ms")
    profiles = p.add_mutually_exclusive_group()
    profiles.add_argument("--regroup", action="store_true",
                          help="Three read-only V4 maps for comparing adjacent reply lengths")
    profiles.add_argument("--combined", action="store_true",
                          help="Only the isolated 121-tag profile, with --repeat-seconds 10 or 3")
    profiles.add_argument("--compact-v4", action="store_true",
                          help="31 read-only markers for the isolated NativeWindow simulator")
    args = p.parse_args()
    if args.leading_zero_ms is not None and args.repeat_seconds != 10:
        p.error("The leading zero experiment keeps RepeatConnection at 10 s")
    cases = CASES if args.leading_zero_ms is None else ("four",)
    if args.regroup or args.compact_v4:
        if args.leading_zero_ms is not None or args.repeat_seconds != 10:
            p.error("Regrouping keeps the original timing")
        cases = (COMPACT,) if args.compact_v4 else REGROUP
    if args.combined:
        if args.leading_zero_ms is not None:
            p.error("The combined experiment keeps the original TCP interval")
        cases = ("pulse_mask",)
    interval = args.leading_zero_ms or 100
    src = args.reviewed_bench_template.read_bytes()
    variants = {key: build(src, key, args.repeat_seconds, interval) for key in cases}
    args.new_directory.mkdir(mode=0o700)
    for case, data in variants.items():
        digest = verify(data, case, args.repeat_seconds, interval)
        target = args.new_directory / ("Late_" + case + ".mbp")
        with target.open("xb") as handle:
            handle.write(data)
        require(verify(target.read_bytes(), case, args.repeat_seconds, interval) == digest)
        print(digest, target.name)


if __name__ == "__main__":
    main()

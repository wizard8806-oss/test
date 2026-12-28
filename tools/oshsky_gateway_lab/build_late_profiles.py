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
from build_oshsky_bench_opc import check, encode, preserve_members

SOURCE = "82502a187237c71ed07c7e4817dbacb16f4ed1fcc903bcd83248b4136344b272"
PORT = "46020"
PERIODS = (10, 3)
CASES = {"one": [2840], "four": list(range(720, 724)),
         "cross": [720, 721, 722, 723, 2669], "counter": list(range(2840, 2857)),
         "adjacent": [2329, 2360]}


def require(condition):
    if not condition:
        raise ValueError("Unexpected laboratory profile")


def parse(data):
    return json.loads(data.decode("cp1251"), object_pairs_hook=preserve_members)


def build(data, case, repeat=10):
    require(case in CASES and type(repeat) is int and repeat in PERIODS)
    require(hashlib.sha256(data).hexdigest() == SOURCE)
    check(data)
    with ZipFile(io.BytesIO(data)) as archive:
        root = parse(archive.read(archive.namelist()[0]))
        companion = archive.read("file1")
    node = root["node"]
    device = node["device"]
    root["Comment"] = "OFFLINE LAB ONLY - read only - " + case
    node["NameInTree"] = "LateLab"
    for prefix in ("", "R1", "R2", "R3"):
        node[prefix + "IPPort"] = PORT
    require(device["RepeatConnection"] == "10")
    device.update(RepeatCount="1", ReinitNode="True", RepeatConnection=str(repeat))
    template, = [t for t in device["tag"] if t["Address"] == "2840"]
    device["tag"] = [dict(template, NameInTree="Test" + str(reg), Address=str(reg))
                     for reg in CASES[case]]
    result = io.BytesIO()
    with ZipFile(result, "w") as dst:
        for name, body in (("Late_" + case + ".mbc", encode(root).encode("cp1251")),
                           ("file1", companion)):
            part = ZipInfo(name, (2026, 12, 28, 0, 0, 0))
            part.create_system = 0
            dst.writestr(part, body, compress_type=ZIP_DEFLATED)
    return result.getvalue()


def verify(data, case, repeat=10):
    require(case in CASES and type(repeat) is int and repeat in PERIODS)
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
            ("LateLab", "TCP/IP", "True", "10", "100"))
    require((dev["Address"], dev["AnswerTimeOut"], dev["RepeatConnection"], dev["RepeatCount"],
             dev["ReinitNode"], dev["RepeatCountForWrite"]) == ("1", "5000", str(repeat), "1", "True", "0"))
    tags = dev["tag"] if isinstance(dev["tag"], list) else [dev["tag"]]
    for tag, reg in zip(tags, CASES[case], strict=True):
        require((tag["NameInTree"], tag["Address"], tag["Access"], tag["Region"],
                 tag["Type"], tag["TypeInDevice"], tag["Enabled"]) ==
                ("Test" + str(reg), str(reg), "ReadOnly", "HOLDING_REGISTERS", "uint16", "uint16", "True"))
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
    args = p.parse_args()
    src = args.reviewed_bench_template.read_bytes()
    variants = {key: build(src, key, args.repeat_seconds) for key in CASES}
    args.new_directory.mkdir(mode=0o700)
    for case, data in variants.items():
        digest = verify(data, case, args.repeat_seconds)
        target = args.new_directory / ("Late_" + case + ".mbp")
        with target.open("xb") as handle:
            handle.write(data)
        require(verify(target.read_bytes(), case, args.repeat_seconds) == digest)
        print(digest, target.name)


if __name__ == "__main__":
    main()

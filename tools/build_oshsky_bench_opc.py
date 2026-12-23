"""Build a private MasterOPC bench file offline. Never install or activate it."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from audit_oshsky_r1m import BINDINGS, BINDINGS_SHA
from oshsky_modbus_readonly import SCHEMA, read_blocks, validate_plan
from review_masteropc_process_tags_01 import preserve_members

TEMPLATE = "9656b4929e704d41fd4ec2160aa8c7bb3f0921707b52b7df887a897d695a3865"
STEM = "STEND_50007_RO117"
BUS = "STEND_50007"
LOOPBACK = "127.0.0.1"
PORT = "50007"


def plan():
    data = BINDINGS.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != BINDINGS_SHA:
        raise ValueError("Unreviewed tag map")
    rows = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    tags = [dict(name=t["item"].removeprefix("codex.Device1."), address=int(t["pdu"]),
                 device_type=t["device_type"], source_type=t["device_type"],
                 source_access=t["permission"], test_access="ReadOnly") for t in rows]
    return validate_plan(dict(schema=SCHEMA, read_only=True, source_sha256=BINDINGS_SHA,
                              max_registers=28, max_gap=16, tags=tags, blocks=read_blocks(tags)))


def encode(tree, level=0):
    """MBC represents siblings as repeated JSON keys, never an array."""
    if isinstance(tree, str):
        return json.dumps(tree, ensure_ascii=False)
    indent = "\t" * level
    parts = []
    for key, value in tree.items():
        for item in value if isinstance(value, list) else [value]:
            parts.append(indent + "\t" + json.dumps(key) + ":\t" + encode(item, level + 1))
    return "{\n" + ",\n".join(parts) + "\n" + indent + "}"


def descriptor(server):
    # Keep only the native empty shell and one holding-register template.
    bus, = [b for b in server["node"] if b["NameInTree"] == "codex"]
    device = bus["device"]
    template = device.pop("tag")
    if (device["NameInTree"], template["NameInTree"]) != ("Device1", "MapVersion"):
        raise ValueError("Unexpected native structure")
    server.update(node=bus, Comment="STEND ONLY - READ ONLY", RemoteNode="False",
                  WebServer="False", OPCUAConnect="False", OPCUAEnable="False",
                  OPCUAHostConnection="False", OPC61850Enable="False", IEC104Connect="False",
                  MQTTConnect="False")
    for key in ("MQTT_HOST", "MQTT_USERID", "MQTT_USERNAME", "MQTT_WILLTOPIC", "MQTT_WILLPAYLOAD",
                "MQTT_TOPICPUBLISHRULE", "MQTT_TOPICSUBSCRIBERULE", "MQTTCaFile",
                "MQTTCertFile", "MQTTKeyFile"):
        server[key] = ""
    bus.update(NameInTree=BUS, TypeNode="TCP/IP", IPAddress=LOOPBACK, IPPort=PORT,
               ModbusOverTCP="True", ProtocolIsAscii="False", IsTransactionID="False",
               RemoteNode="False", RemoteIp=LOOPBACK, ConnectOfServer="False",
               ConnectOfSlave="False", UseReservedChannels="False", GSMModem="False",
               ModemPhoneNumber="", ModemInitString="", EnableScript="False", SourceCodeScript="")
    for i in range(1, 4):
        # No other target even in the disabled spare fields.
        bus.update({"R" + str(i) + k: v for k, v in {
            "ChannelEnable": "False", "IPAddress": LOOPBACK, "IPPort": PORT,
            "GSMModem": "False", "TurnAuto": "False"}.items()})
    device.update(Address="1", AnswerTimeOut="5000", StartNow="False", EnableScript="False",
                  SourceCodeScript="", EnableGroupQ="True", MaxCountHoldingsRegisters="28",
                  MaxCountBreakInRegisters="16", OwnerIpEnable="False", OwnerIp=LOOPBACK,
                  OwnerPhoneEnable="False", OwnerPhone="", Retranslation="False",
                  RepeatCountForWrite="0", ResetCommands="True", StringChangeBytesINT32="10325476")
    template.update(Access="ReadOnly", Region="HOLDING_REGISTERS", Enabled="True",
                    IsWriteRegister="False", AddressWriteRegister="0", WriteCmd6="False",
                    IEC104_Write="false", ResetCommand="True", ReadAfterWrite="False",
                    TegCalculation="False", EnableProgramAfterTagRead="False", SourceCodeRead="",
                    EnableProgramBeforeTagWrite="False", SourceCodeWrite="", StringChangeBytes="10325476")
    device["tag"] = [
        dict(template, NameInTree=t["name"], Address=str(t["address"]),
             Type=t["device_type"], TypeInDevice=t["device_type"],
             UBSDevice="False" if t["device_type"] == "uint32" else "True")
        for t in plan()["tags"]
    ]
    return encode(server).encode("cp1251")


def check(data):
    with ZipFile(io.BytesIO(data)) as z:
        if z.namelist() != [STEM + ".mbc", "file1"] or z.testzip():
            raise ValueError("Unexpected archive contents")
        body = z.read(STEM + ".mbc").decode("cp1251")
    if ("50008" in body or "codex" in body.lower() or "ReadWrite" in body or
            set(re.findall(r"\b(?:\d+\.){3}\d+\b", body)) != {LOOPBACK}):
        raise ValueError("Unexpected destination or access")
    root = json.loads(body, object_pairs_hook=preserve_members)
    bus = root["node"]
    device = bus["device"]
    if (bus["NameInTree"], bus["IPAddress"], bus["IPPort"], device["NameInTree"],
            device["Address"]) != (BUS, LOOPBACK, PORT, "Device1", "1"):
        raise ValueError("Unexpected bench target")
    for record, keys in (
        (root, ("RemoteNode", "MQTTConnect", "WebServer", "OPCUAConnect", "OPCUAEnable",
                "OPC61850Enable", "IEC104Connect")),
        (bus, ("RemoteNode", "UseReservedChannels", "R1ChannelEnable", "R2ChannelEnable",
               "R3ChannelEnable", "ConnectOfServer", "ConnectOfSlave", "EnableScript", "GSMModem")),
        (device, ("EnableScript", "Retranslation", "OwnerIpEnable", "OwnerPhoneEnable")),
    ):
        if any(record[k] != "False" for k in keys):
            raise ValueError("Unexpected service, script or spare channel")
    if (device["StartNow"], device["RepeatCountForWrite"]) != ("False", "0"):
        raise ValueError("Unexpected start or retry setting")
    for tag, row in zip(device["tag"], plan()["tags"], strict=True):
        expected = dict(NameInTree=row["name"], Address=str(row["address"]),
                        Region="HOLDING_REGISTERS", Type=row["device_type"],
                        TypeInDevice=row["device_type"], Enabled="True", Access="ReadOnly",
                        IsWriteRegister="False", EnableProgramBeforeTagWrite="False",
                        EnableProgramAfterTagRead="False", IEC104_Write="false",
                        TegCalculation="False", StringChangeBytes="10325476",
                        UBSDevice="False" if row["device_type"] == "uint32" else "True")
        if any(tag.get(k) != v for k, v in expected.items()):
            raise ValueError("Tag differs from the bench map")
    return hashlib.sha256(data).hexdigest()


def build(template, directory):
    raw = template.read_bytes()
    if hashlib.sha256(raw).hexdigest() != TEMPLATE:
        raise ValueError("Expected the reviewed private MBP template")
    out = io.BytesIO()
    with ZipFile(io.BytesIO(raw)) as src, ZipFile(out, "w") as dst:
        base, = [n for n in src.namelist() if n.lower().endswith(".mbc")]
        root = json.loads(src.read(base).decode("cp1251"), object_pairs_hook=preserve_members)
        # Keep only the unmodified native companion alongside the new descriptor.
        for name, payload in ((STEM + ".mbc", descriptor(root)), ("file1", src.read("file1"))):
            member = ZipInfo(name, date_time=(2026, 12, 23, 0, 0, 0))
            member.create_system = 0
            dst.writestr(member, payload, compress_type=ZIP_DEFLATED)
    data = out.getvalue()
    check(data)
    target = directory / (STEM + ".mbp")
    with target.open("xb") as f:
        f.write(data)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("template", type=Path)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    path = build(args.template, args.directory)
    print(path.name, check(path.read_bytes()))

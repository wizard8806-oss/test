"""Check a saved MasterOPC configuration without opening OPC or changing its files."""

import argparse
import csv
import hashlib
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

from review_masteropc_process_tags_01 import preserve_members

BINDINGS = (
    Path(__file__).resolve().parents[1] / "docs/reports/assets/oshsky-antenna-50684ff/replay/bindings.csv"
)
BINDINGS_SHA = "4d9101e711598f2a31dbbd1e9016c3257742ac720324b524ec1cdc78bff4c2a5"
LOOPBACK = "127.0.0.1"
PORT = "50007"
BENCH = "Стенд"
WRITABLE = frozenset(("RemotePrepare", "RemoteConfirm", "PressureSP_Command"))


def read_nodes(data):
    with ZipFile(BytesIO(data)) as z:
        names = z.namelist()
        if (
            len(names) != 2
            or "file1" not in names
            or sum(i.file_size for i in z.infolist()) > 8 * 1024 * 1024
            or z.testzip()
        ):
            raise ValueError("Неизвестный архив MBP")
        (name,) = [n for n in names if n.lower().endswith(".mbc")]
        body = z.read(name)
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = body.decode("cp1251")
    nodes = json.loads(text, object_pairs_hook=preserve_members)["node"]
    if not isinstance(nodes, list):
        raise ValueError("Нужны оба узла MasterOPC")
    return nodes


def validate(data):
    """Verify both independent local routes and their tag maps, never issue a read or write."""
    nodes = read_nodes(data)
    inventory = BINDINGS.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(inventory).hexdigest() != BINDINGS_SHA:
        raise ValueError("Нужна проверенная карта r1q")
    expected = {
        r["item"].removeprefix("codex.Device1."): r
        for r in csv.DictReader(inventory.decode("utf-8-sig").splitlines())
    }
    for name, port in (("codex", "50008"), (BENCH, PORT)):
        hits = [n for n in nodes if n["NameInTree"].casefold() == name.casefold()]
        if len(hits) != 1 or hits[0]["NameInTree"] != name:
            raise ValueError("Нет однозначного имени узла " + name)
        node = hits[0]
        device = node["device"]
        if (
            (node["IPAddress"], node["IPPort"]) != (LOOPBACK, port)
            or not isinstance(device, dict)
            or device["NameInTree"] != "Device1"
            or device["Address"] != "1"
            or node["UseReservedChannels"] != "False"
            or node["EnableScript"] != "False"
            or device["EnableScript"] != "False"
            or device["Retranslation"] != "False"
        ):
            raise ValueError("Проверить независимость маршрута " + name)
        tags = {t["NameInTree"]: t for t in device["tag"]}
        if len(tags) != len(device["tag"]) or set(tags) != set(expected):
            raise ValueError("Проверить полный набор из 117 тегов " + name)
        for key, spec in expected.items():
            tag = tags[key]
            required = dict(
                Region="HOLDING_REGISTERS",
                Address=spec["pdu"],
                TypeInDevice=spec["device_type"],
                Enabled="True",
                Access=spec["permission"],
                TegCalculation="False",
                EnableProgramAfterTagRead="False",
                EnableProgramBeforeTagWrite="False",
            )
            if key in WRITABLE:
                required.update(IsWriteRegister="False")
            if spec["device_type"] == "uint32":
                required.update(UBSDevice="False", StringChangeBytes="10325476")
            if any(tag.get(k) != v for k, v in required.items()):
                raise ValueError("Проверить настройки " + name + ".Device1." + key)
    return len(expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    print("Проверено тегов на каждом узле", validate(parser.parse_args().profile.read_bytes()))

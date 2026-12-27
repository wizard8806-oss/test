"""Check a saved MasterOPC configuration and prepare a separate offline copy for the bench."""

import argparse
from copy import copy
import csv
import hashlib
from io import BytesIO
import json
import re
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


MANUAL = {f"Pump{i}ManualFrequencyViewRaw": 2179 + i for i in range(1, 5)}
VERSION_TAGS = {"ManualOutputsVersion": 2498, "ManualCodeVersion": 2499}
PROFILE = "Kut_Stand_Manual_OFFLINE.mbp"
PAIR_PROFILE = "Kut_Stand_V4_OFFLINE.mbp"
FREQUENCIES = {**MANUAL, "FollowersFrequencyRaw": 2110}


def descriptor(data):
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
    return (
        name,
        text,
        "utf-8-sig"
        if body.startswith(b"\xef\xbb\xbf")
        else ("utf-8" if text.encode("utf8") == body else "cp1251"),
    )


def read_nodes(data):
    nodes = json.loads(descriptor(data)[1], object_pairs_hook=preserve_members)["node"]
    if not isinstance(nodes, list):
        raise ValueError("Нужны оба узла MasterOPC")
    return nodes


def validate(data, *, manual=False, pair=False):
    """Verify both independent local routes and their tag maps, never issue a read or write."""
    if manual and pair:
        raise ValueError("Неоднозначная версия профиля")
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
            or (pair and (device.get("RepeatCountForWrite") != "0" or device.get("ResetCommands") != "True"))
        ):
            raise ValueError("Проверить независимость маршрута " + name)
        if pair or (manual and name == BENCH):
            expected.update(
                {
                    k: dict(pdu=str(v), device_type="uint16", permission="ReadOnly")
                    for k, v in VERSION_TAGS.items()
                }
            )
        tags = {t["NameInTree"]: t for t in device["tag"]}
        if len(tags) != len(device["tag"]) or set(tags) != set(expected):
            raise ValueError(f"Проверить полный набор из {len(expected)} тегов " + name)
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
            if (pair and key in FREQUENCIES) or (name == BENCH and key in MANUAL):
                required.update(IsWriteRegister="False")
                if manual or pair:
                    required.update(Access="ReadWrite", ReadAfterWrite="True")
            if key in WRITABLE:
                required.update(IsWriteRegister="False")
            if pair and required["Access"] == "ReadWrite":
                required.update(Type="uint32", ResetCommand="True", IsWriteRegister="False")
            if spec["device_type"] == "uint32":
                required.update(UBSDevice="False", StringChangeBytes="10325476")
            if any(tag.get(k) != v for k, v in required.items()):
                raise ValueError("Проверить настройки " + name + ".Device1." + key)
    return len(expected)


def manual_profile(data):
    """Edit four existing bench setpoint tags. Preserve every other node and file1."""
    return _profile(data, False)


def pair_profile(data):
    """Two independent V4 routes. Input must be the unchanged 117 + 117 map."""
    return _profile(data, True)


def _profile(data, pair):
    validate(data)
    name, text, codec = descriptor(data)
    reader = json.JSONDecoder(object_pairs_hook=preserve_members)
    original = reader.decode(text)
    allowed = FREQUENCIES if pair else MANUAL
    for branch in (("codex", BENCH) if pair else (BENCH,)):
        (node,) = [n for n in original["node"] if n["NameInTree"] == branch]
        tags = node["device"]["tag"]
        start, end = find_member(text, "node", node)
        section = text[start:end]
        edits = []
        _, pos = find_member(section, "tag", tags[-1])
        for tag in tags:
            if tag["NameInTree"] not in allowed:
                continue
            if (
                tag["Address"] != str(allowed[tag["NameInTree"]])
                or tag["Access"] != "ReadOnly"
                or tag.get("IsWriteRegister") != "False"
                or tag.get("Type") != "uint32"
            ):
                raise ValueError("Проверить тип и адрес задания частоты")
            a, b = find_member(section, "tag", tag)
            tag.update(Access="ReadWrite", ReadAfterWrite="True")
            if pair:
                tag["ResetCommand"] = "True"
            edits.append((a, b, json.dumps(tag, ensure_ascii=False)))
        (seed,) = [t for t in tags if t["NameInTree"] == "PlcSchemaVersion"]
        # Additional readbacks of the two startup guards used by the panel.
        extras = [dict(seed, NameInTree=k, Address=str(v)) for k, v in VERSION_TAGS.items()]
        if len(edits) != len(allowed) or any(isinstance(x, (list, dict)) for t in tags for x in t.values()):
            raise ValueError("Проверить формат заданий частоты")
        edits.append((pos, pos, "".join(',\r\n"tag":' + json.dumps(t, ensure_ascii=False) for t in extras)))
        for a, b, change in sorted(edits, reverse=True):
            section = section[:a] + change + section[b:]
        if pair:
            # Retry only by a new operator action. Do not modify read retry timing.
            device = node["device"]
            if device.get("RepeatCountForWrite") not in ("0", "3"):
                raise ValueError("Проверить число повторов записи")
            section, count = re.subn(
                r'("RepeatCountForWrite"\s*:\s*)"[03]"', r'\g<1>"0"', section
            )
            if count != 1:
                raise ValueError("Неоднозначная настройка повтора записи")
            device["RepeatCountForWrite"] = "0"
        tags.extend(extras)
        text = text[:start] + section + text[end:]
    body = text.encode(codec)
    target = BytesIO()
    with ZipFile(BytesIO(data)) as old, ZipFile(target, "w") as out:
        out.comment = old.comment
        for entry in old.infolist():
            item = copy(entry)
            if item.filename == name:
                item.filename = Path(PAIR_PROFILE if pair else PROFILE).with_suffix(".mbc").name
                out.writestr(item, body)
            else:
                out.writestr(item, old.read(entry))
    output = target.getvalue()
    validate(output, manual=not pair, pair=pair)
    if reader.decode(descriptor(output)[1]) != original:
        raise ValueError("Неожиданные изменения за пределами заданий частоты и версий")
    return output


def find_member(text, key, target):
    decoder = json.JSONDecoder(object_pairs_hook=preserve_members)
    found = []
    for m in re.finditer(r'"' + key + r'"\s*:\s*(?=\{)', text):
        value, end = decoder.raw_decode(text, m.end())
        if value == target:
            found.append((m.end(), end))
    if len(found) != 1:
        raise ValueError("Неоднозначный объект " + key)
    return found[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    print("Проверено тегов на каждом узле", validate(parser.parse_args().profile.read_bytes()))

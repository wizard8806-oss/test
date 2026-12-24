"""Private offline pair for the reviewed Oshsky OPC117 and 2.6.15 project.

No active file writes, executable launches or connections. Only two source
files from Simple-Scada and one MBP are read. Never publish the resulting MBP.
"""
import argparse
from copy import copy
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import re
import struct
from zipfile import BadZipFile, ZipFile

from check_oshsky_runtime_types import bindings, counter_order, inspect, nodes, read_opc
from prepare_oshsky_trends import prepare, require
from review_masteropc_process_tags_01 import preserve_members

PROFILE = "oshsky_remote_control_117_r2_native.mbp"
SOURCE = "4aef513d840d71810316e474453f482c5ad3ad8974a13f000d753da1ede43400"
PUMPS = tuple(f"Pump{i}RunMinutes" for i in range(1, 5))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def patch_descriptor(data, device):
    """Replace only the four scoped Boolean strings. Preserve repeated JSON keys."""
    tags = [t for t in nodes(device) if t.get("Category") == "Teg"]
    require(len(tags) == 117 and device.get("StringChangeBytesINT32") == "32107654",
            "Профиль устройства отличается от проверенного")
    wanted = {}
    for i, name in enumerate(PUMPS):
        items = [t for t in tags if t.get("NameInTree") == name]
        require(len(items) == 1, "Проверить число тегов наработки")
        tag, = items
        expected = dict(Region="HOLDING_REGISTERS", Address=str(2200+2*i),
                        Access="ReadOnly", Type="uint32", TypeInDevice="uint32",
                        TegCalculation="False", UBSDevice="True", StringChangeBytes="10325476")
        require(all(tag.get(k) == v for k, v in expected.items()), f"Неожиданные поля {name}")
        wanted[name] = tag

    encoding = "utf-8-sig" if data.startswith(b"\xef\xbb\xbf") else "utf-8"
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        encoding = "cp1251"
        text = data.decode(encoding)
    require(text.encode(encoding) == data, "Проверьте кодировку")
    decoder = json.JSONDecoder(object_pairs_hook=preserve_members)
    edits = {}
    for match in re.finditer(r'"tag"\s*:\s*(?=\{)', text):
        obj, end = decoder.raw_decode(text, match.end())
        name = obj.get("NameInTree")
        if name not in wanted:
            continue
        require(name not in edits and obj == wanted[name], "Неоднозначная область счётчика")
        flags = list(re.finditer(r'"UBSDevice"\s*:\s*"(True)"', text[match.end():end]))
        require(len(flags) == 1, "Неоднозначный флаг наследования")
        edits[name] = match.end()+flags[0].start(1)
    require(edits.keys() == wanted.keys(), "Найдены не все четыре флага")
    for start in sorted(edits.values(), reverse=True):
        text = text[:start] + "False" + text[start+4:]
    return text.encode(encoding)


def corrected_mbp(original, svr):
    require(sha(original) == SOURCE, "Профиль изменён после предыдущей проверки. Нужна сверка")
    device = read_opc(io.BytesIO(original))
    old = list(bindings(io.BytesIO(original), svr))
    require(all("inherit" in t and counter_order(t) == "3210" for t in old),
            "Исходная привязка отличается")
    output = io.BytesIO()
    with ZipFile(io.BytesIO(original)) as source, ZipFile(output, "w") as out:
        out.comment = source.comment
        for member in source.infolist():
            data = source.read(member)
            if member.filename.lower().endswith(".mbc"):
                require(member.filename.lower() == Path(PROFILE).with_suffix(".mbc").name, "Имена MBP и MBC не совпали")
                data = patch_descriptor(data, device)
            out.writestr(copy(member), data)
    result = output.getvalue()
    with ZipFile(io.BytesIO(original)) as a, ZipFile(io.BytesIO(result)) as b:
        require(a.namelist() == b.namelist() and b.testzip() is None
                and all(a.read(n) == b.read(n) for n in a.namelist() if not n.lower().endswith(".mbc")),
                "Другие файлы профиля изменились")
    for tag in nodes(device):
        if tag.get("Category") == "Teg" and tag.get("NameInTree") in PUMPS:
            tag["UBSDevice"] = "False"
    require(device == read_opc(io.BytesIO(result)), "Постороннее изменение в устройстве")
    require(all(ok for _, ok in inspect(io.BytesIO(result), svr)),
            "Типы или порядок слов не прошли повторную проверку")
    return result


def build(project, profile, folder, earlier=None):
    require(__debug__, "Проверки Python отключены")
    project, profile, folder = project.resolve(strict=True), profile.resolve(strict=True), folder.resolve()
    require(not folder.exists() and project not in folder.parents and profile.parent not in folder.parents
            and all(p.name.casefold() not in ("projects", "servercfg") and not (p/"Project.spr").exists()
                    for p in folder.parents), "Нужна новая личная папка вне установленных проектов")
    trends, svr = project/"Trends.str", project/"Variables.svr"
    files = (trends, svr, profile)
    require(profile.name.casefold() == PROFILE and
            all(p.is_file() and 0 < p.stat().st_size <= 16777216 for p in files),
            "Проверить исходные файлы")
    inputs = [p.read_bytes() for p in files]
    chart = prepare(inputs[0], inputs[1])
    if earlier is not None:
        require(earlier.read_bytes() == chart, "Ранее подготовленный график отличается")
    mbp = corrected_mbp(inputs[2], svr)
    require([p.read_bytes() for p in files] == inputs, "Исходники изменились")
    hashes = {PROFILE:sha(mbp), "Trends.str":sha(chart)}
    folder.mkdir(mode=0o700)
    for name, content in (("Trends.str", chart), (PROFILE, mbp)):
        dest = folder/name
        with dest.open("xb") as out:
            out.write(content)
        require(sha(dest.read_bytes()) == hashes[name], "Не подтверждено сохранение")
    require([p.read_bytes() for p in files] == inputs, "Изменились файлы на диске")
    with (folder/"CHECKED.txt").open("x", encoding="utf-8-sig") as note:
        note.write("Офлайн. Требуется проверка в редакторах. Рабочие проекты не переключались.\n")
        note.write("Исходные файлы\n")
        for p, data in zip(files, inputs):
            note.write(f"{sha(data)}  {p.name}\n")
        note.write("Подготовленные копии\n")
        for name, digest in hashes.items():
            note.write(f"{digest}  {name}\n")
    return hashes


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--project", type=Path, default=Path.home()/"Documents/Simple-Scada 2/Projects/oshsky_alarm7_3de532a_clean")
    config = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))/"InSAT/MasterOPC Universal Modbus Server/SERVERCFG"
    cli.add_argument("--opc", type=Path, default=config/PROFILE)
    cli.add_argument("--earlier", type=Path, help="Compare with the existing offline Trends.str")
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    cli.add_argument("--output", type=Path, default=base/datetime.now().strftime("Oshsky-Office-%Y%m%d-%H%M%S"))
    args = cli.parse_args()
    try:
        build(args.project, args.opc, args.output, args.earlier)
    except (OSError, BadZipFile, ValueError, AssertionError, KeyError, struct.error, TypeError) as exc:
        reason = str(exc) if type(exc) is ValueError else type(exc).__name__
        cli.exit(1, "Комплект не подтверждён. " + reason + "\n")
    print("Копии готовы. Четыре счётчика минут и шесть рядов графика.")
    print("Нужна проверка в редакторах. Действующие настройки не изменены.")
    print(args.output)


if __name__ == "__main__":
    main()

"""Read only the four runtime bindings in saved MasterOPC and Simple-SCADA files."""
import argparse
import json
import os
from pathlib import Path
import re
import struct
import sys
from zipfile import BadZipFile, ZipFile

from review_masteropc_process_tags_01 import preserve_members
from verify_scada_variable_metadata_native import Layout


def nodes(obj):
    if isinstance(obj, list):
        for child in obj:
            yield from nodes(child)
    elif isinstance(obj, dict):
        yield obj
        for child in obj.values():
            yield from nodes(child)


def read_opc(path):
    with ZipFile(path) as archive:
        entries = [e for e in archive.infolist() if e.filename.lower().endswith(".mbc")]
        if len(entries) != 1 or entries[0].file_size > 4 * 1024 * 1024:
            raise ValueError("Нет единственного дескриптора MBC")
        raw = archive.read(entries[0])
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1251")
    tree = json.loads(text, object_pairs_hook=preserve_members)
    buses = [x for x in nodes(tree) if x.get("Category") == "Bus" and x.get("NameInTree") == "codex"]
    devices = [x for x in nodes(buses) if x.get("Category") == "Device" and x.get("NameInTree") == "Device1"]
    if len(buses) != 1 or len(devices) != 1:
        raise ValueError("Нужно ровно одно устройство codex.Device1")
    return devices[0]


def field(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_]{1,24}",value) else "?"


def inspect(opc, svr):
    if not __debug__:
        raise ValueError("Не отключайте проверки Python")
    device = read_opc(opc)
    if svr.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Неизвестный формат Variables.svr")
    variables = Layout(svr.read_bytes()).run().records
    tags = [x for x in nodes(device) if x.get("Category") == "Teg"]
    for i in range(4):
        name = f"Pump{i+1}RunMinutes"
        item = "codex.Device1." + name
        src = [x for x in tags if x.get("NameInTree") == name]
        dst = [x for x in variables if x["address"] == item]
        if len(src) != 1 or len(dst) != 1:
            yield f"{name}   Неоднозначная привязка. OPC {len(src)}, SCADA {len(dst)}", False
            continue
        tag, var = src[0], dst[0]
        addr, dev, server = (field(tag.get(k)) for k in ("Address","TypeInDevice","Type"))
        scada = "dtLongWord (7)" if var["type"] == 7 else f"код {var['type']}"
        expected = dev == server == "uint32" and var["type"] == 7
        direct = (addr == str(2200 + 2*i) and tag.get("Region") == "HOLDING_REGISTERS"
                  and tag.get("TegCalculation") == "False" and var["external"] == 1
                  and var["offset"] == var["scaling"] == 0 and var["bit"] == -1)
        yield (f"{name}  R{addr}   {dev}  ->  {server}  ->  {scada}"
               f"   {'OK' if expected and direct else 'ПРОВЕРИТЬ'}"), expected and direct
        yield (f"   UBSDevice={field(tag.get('UBSDevice'))}   тег={field(tag.get('StringChangeBytes'))}"
               f"   устройство={field(device.get('StringChangeBytesINT32'))}"
               f"   ID={var['id']}  бит={var['bit']}  сдвиг={var['offset']}  масштаб={var['scaling']}"), True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cfg = Path(os.getenv("PROGRAMDATA", r"C:\ProgramData")) / "InSAT/MasterOPC Universal Modbus Server/SERVERCFG"
    project = Path.home() / "Documents/Simple-Scada 2/Projects/oshsky_alarm7_3de532a_clean"
    parser.add_argument("--opc", type=Path, default=cfg / "oshsky_remote_control_117_r2_native.mbp")
    parser.add_argument("--scada", type=Path, default=project / "Variables.svr")
    args = parser.parse_args()
    for name, path in [("профиль MasterOPC", args.opc), ("Variables.svr рабочего проекта", args.scada)]:
        if not path.is_file():
            sys.exit("Не найден " + name + ". Сверьте расположение проекта.")
    try:
        rows = list(inspect(args.opc, args.scada))
    except (ValueError, OSError, BadZipFile, AssertionError, TypeError, struct.error, KeyError):
        sys.exit("Разбор не завершён. Типы не подтверждены. Исходные файлы не изменены.")
    print("Ошский. Файлы на диске. Только чтение.\n")
    print("Наработка      Адрес   Устройство  ->  Сервер OPC  ->  Simple-SCADA")
    for line, _ in rows:
        print(line)
    if not all(ok for _, ok in rows):
        sys.exit("\nЕсть отличия. Ничего не изменено.")
    print("\nВсе четыре привязки соответствуют UInt32. Порядок слов проверяется отдельно.")


if __name__ == "__main__":
    main()

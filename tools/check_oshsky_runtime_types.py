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


def bindings(opc, svr):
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
            yield dict(tag=name, opc_count=len(src), scada_count=len(dst))
            continue
        tag, var = src[0], dst[0]
        addr, dev, server = (field(tag.get(k)) for k in ("Address","TypeInDevice","Type"))
        yield dict(tag=name, address=addr, device_type=dev, server_type=server,
                   scada_type=var["type"], variable_id=var["id"], external=var["external"],
                   bit=var["bit"], offset=var["offset"], scaling=var["scaling"],
                   raw=tag.get("TegCalculation") == "False",
                   holding=tag.get("Region") == "HOLDING_REGISTERS",
                   inherit=field(tag.get("UBSDevice")), tag_order=field(tag.get("StringChangeBytes")),
                   device_order=field(device.get("StringChangeBytesINT32")))


def counter_order(row):
    """Active MBP permutation for two FATEK words, low word transmitted first."""
    key = {"True": "device_order", "False": "tag_order"}.get(row["inherit"])
    if not key:
        return None
    order = row[key][:4]
    return order if sorted(order) == list("0123") else None


def inspect(opc, svr):
    for i, row in enumerate(bindings(opc, svr)):
        if "opc_count" in row:
            yield ("{tag}   Неоднозначная привязка. OPC {opc_count}, SCADA {scada_count}".format(**row)), False
            continue
        scada = "dtLongWord (7)" if row["scada_type"] == 7 else f"код {row['scada_type']}"
        expected = row["device_type"] == row["server_type"] == "uint32" and row["scada_type"] == 7
        direct = (row["address"] == str(2200 + 2*i) and row["holding"] and row["raw"]
                  and row["external"] == 1 and row["offset"] == row["scaling"] == 0 and row["bit"] == -1)
        yield ("{tag}  R{address}   {device_type}  ->  {server_type}  ->  ".format(**row)
               + scada + ("   OK" if expected and direct else "   ПРОВЕРИТЬ")), expected and direct
        order = counter_order(row)
        # Each register arrives MSB first. The low register comes first.
        order_ok = order == "1032"
        verdict = {"1032": "младшее слово первым", "3210": "слова переставлены"}.get(
            order, "проверить порядок байтов")
        detail = ("   UBSDevice={inherit}   тег={tag_order}   устройство={device_order}"
                  "   ID={variable_id}  бит={bit}  сдвиг={offset}  масштаб={scaling}").format(**row)
        yield f"{detail}   активно {order or '?'} ({verdict})", order_ok


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cfg = Path(os.getenv("PROGRAMDATA", r"C:\ProgramData")) / "InSAT/MasterOPC Universal Modbus Server/SERVERCFG"
    project = Path.home() / "Documents/Simple-Scada 2/Projects/oshsky_alarm7_3de532a_clean"
    parser.add_argument("--opc", type=Path, default=cfg / "oshsky_remote_control_117_r2_native.mbp")
    parser.add_argument("--scada", type=Path, default=project / "Variables.svr")
    parser.add_argument("--json", action="store_true", help="Only four filtered records for the office relay")
    args = parser.parse_args()
    for name, path in [("профиль MasterOPC", args.opc), ("Variables.svr рабочего проекта", args.scada)]:
        if not path.is_file():
            sys.exit("Не найден " + name + ". Сверьте расположение проекта.")
    try:
        if args.json:
            print(json.dumps(list(bindings(args.opc, args.scada))))
            return
        rows = list(inspect(args.opc, args.scada))
    except (ValueError, OSError, BadZipFile, AssertionError, TypeError, struct.error, KeyError):
        sys.exit("Разбор не завершён. Типы не подтверждены. Исходные файлы не изменены.")
    print("Ошский. Файлы на диске. Только чтение.\n")
    print("Наработка      Адрес   Устройство  ->  Сервер OPC  ->  Simple-SCADA")
    for line, _ in rows:
        print(line)
    if not all(ok for _, ok in rows):
        sys.exit("\nЕсть отличия. Ничего не изменено.")
    print("\nЧетыре привязки UInt32. В сохранённом профиле младшее слово идёт первым.")


if __name__ == "__main__":
    main()

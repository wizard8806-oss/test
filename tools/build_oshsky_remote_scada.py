"""Build a separate remote-control SCADA copy from the preserved native r5a.

Does not activate a Server, import OPC, write a controller or copy an archive.
The ClientConnected header was calibrated in native Editor 2.6.15.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import struct

from build_native_operator_console_01 import Builder, string
from build_oshsky_selective_scada import once, variables, with_reset_operator_access
from patch_oshsky_scada_radio_reader import pack, parse_scripts

ROOT = Path(__file__).resolve().parents[1]
TAGS = dict(zip(("RemotePrepare", "RemoteConfirm", "RemoteVersion", "RemotePhase",
                "RemoteAction", "RemoteTicket", "RemoteReason", "RemoteSource",
                "RemoteAliveCounter", "RemoteResetSnapshot"), range(3640, 3650)))
WRITABLE = {"RemotePrepare", "RemoteConfirm"}
SOURCE = {
    "Project.spr": "4555f20a840001f4b487bc08189c630ce9ea9ba9f8893fad201d937207b3ed99",
    "Pages.spg": "481b1252d6b11e5e64a6093988c69ec8cc3a8a036b72e4422577ba05f5a12b33",
    "Scripts/Scripts.ssc": "13ea3d038280caaae896f357136a95042349f3e489360208836b30334d107ce3",
}
CONNECTED = bytes.fromhex("0102010200000100005c4dffff00000000")
BUTTONS = [("RemoteAutoStart", "Пуск станции AUTO", 1),
           ("RemoteAutoStop", "Стоп станции AUTO", 2)]
for index in range(1, 5):
    BUTTONS += [(f"RemoteStart{index}", "Пуск", 10+index),
                (f"RemoteStop{index}", "Стоп", 20+index)]
PUBLIC = """procedure OshRemotePrepare(Action: Integer; const Client, UserLabel: string; UserID: Int64);
procedure OshRemoteConfirm(const Client, UserLabel: string; UserID: Int64);
procedure OshRemoteObserve;
procedure OshRemoteClientConnected;
"""


def scripts(raw):
    rows = parse_scripts(raw)
    first = struct.unpack_from("<q", raw)[0]
    names = [n for _, n, _, _ in rows]
    if len(rows) != 94 or any(n.startswith("Remote") for n in names):
        raise ValueError("Expected the preserved 94-script r5a")
    events = {name: first+i for i, name in enumerate(
        [b[0] for b in BUTTONS]+["RemoteConfirmButton", "RemoteReturn", "RemoteConnected"])}
    folder_len = struct.unpack_from("<I", raw, 8)[0]
    count_at = 12+folder_len+4
    if struct.unpack_from("<I", raw, count_at)[0] != len(rows):
        raise ValueError("Script folder differs")
    out = bytearray(raw[:count_at+4])
    struct.pack_into("<q", out, 0, first+len(events))
    struct.pack_into("<I", out, count_at, len(rows)+len(events))
    click = next(head for _, name, head, _ in rows if name == "R3Open_OnClick")
    pas = (ROOT/"assets/scada/oshsky-ux-r4/OshskyRemoteControl.pas").read_text(encoding="utf8").rstrip()
    declaration_end = pas.index("function RemoteCodeValid(")
    for ident, name, head, lines in rows:
        src = "\n".join(lines)
        if name == "StationDiagnostics":
            src = once(src, "interface\n", "interface\n"+PUBLIC)
            src = once(src, "implementation\n", "implementation\n"+pas[:declaration_end])
            at = src.rfind("\nend.")
            if at < 0:
                raise ValueError("Diagnostics terminator absent")
            src = src[:at]+"\n"+pas[declaration_end:]+src[at:]
        elif name == "StationDiagnosticsTimer":
            src = once(src, "  OshResetObserve;", "  OshResetObserve;\n  OshRemoteObserve;")
        elif name == "OperatorConsole":
            for i in range(1, 5):
                old = f"R4Hours{i}.Text:='Насос {i} · '+Hours+' ч';"
                new = old+f"\n      RemoteData{i}.Text:=Hz+' Гц  ·  '+Amps+' А  ·  '+Hours+' ч';"
                new += f"\n      RemoteState{i}.Text:=State+' / RUN '+Run+' / код '+Fault;"
                new += f"\n      RemoteSetting{i}.Text:='Задание: '+Setting+' Гц';"
                src = once(src, old, new)
        out.extend(struct.pack("<q", ident)+string(name, True)+head+pack(src.split("\n")))
    code = {name: f"OshRemotePrepare({action},GetClientName,GetUserName,GetUserID);"
            for name, _, action in BUTTONS}
    code.update(RemoteConfirmButton="OshRemoteConfirm(GetClientName,GetUserName,GetUserID);",
                RemoteReturn="UiGoPage('PageProcess',GetClientName);",
                RemoteConnected="OshRemoteClientConnected;")
    for name, ident in events.items():
        out.extend(struct.pack("<q", ident)+string(name+"_Event", True)
                   +(CONNECTED if name == "RemoteConnected" else click)
                   +pack(["begin", "  "+code[name], "end."]))
    result = bytes(out)
    parsed = parse_scripts(result)
    if len(parsed) != len(rows)+len(events):
        raise ValueError("Script round trip differs")
    return result, events


def screen(raw, events):
    next_id, count = struct.unpack_from("<qI", raw)
    if (next_id, count) != (11, 7) or string("PageRemoteControl") in raw:
        raise ValueError("Expected the seven-page saved r5a")
    builder = Builder(json.loads((ROOT/"ui/native-console/catalog.json").read_text(encoding="utf8")))
    builder.uid = 1900000
    records = []

    def text(name, label, rect, scale=.95, bg=0x172B37, fg=0xF4F7F8):
        records.append(builder.text(name, label, rect, scale, bg, fg, events.get(name, -1)))

    text("RemoteBase", "", (0, 64, 1920, 1016))
    text("RemoteTitle", "Ошский · Пуск / Стоп", (54, 97, 1350, 64), 1.3)
    text("RemoteReturn", "К станции", (1510, 100, 350, 44), bg=0x203745)
    text("RemoteInstruction", "Выбор → свежий номер ПЛК → подтверждение. Физический режим и защиты сохраняют приоритет.",
         (54, 167, 1812, 54), .85)
    for name, label, action in BUTTONS[:2]:
        text(name, label, (54 if action == 1 else 512, 237, 438, 64),
             fg=0x81D5A4 if action == 1 else 0xF18C89, bg=0x203745)
    for i in range(1, 5):
        x = 54+(i-1)*458
        text(f"RemoteCard{i}", "", (x, 335, 438, 454), bg=0x203745)
        text(f"RemotePump{i}", f"Насос {i}", (x+16, 357, 406, 52), 1.2, 0x203745)
        text(f"RemoteData{i}", "-- Гц  ·  -- А  ·  -- ч", (x+16, 431, 406, 54), .95, 0x203745)
        text(f"RemoteState{i}", "Нет данных / RUN -- / код --", (x+16, 498, 406, 64), .82, 0x203745)
        text(f"RemoteSetting{i}", "Задание: -- Гц", (x+16, 575, 406, 46), .9, 0x203745)
        for stop in (False, True):
            text(f"Remote{'Stop' if stop else 'Start'}{i}", "Стоп" if stop else "Пуск",
                 (x+16+int(stop)*210, 679, 196, 64), 1.1, 0x172B37,
                 0xF18C89 if stop else 0x81D5A4)
    text("RemoteStatus", "Нет свежего контракта ПЛК 27432", (54, 829, 1812, 100), .95)
    text("RemoteConfirmButton", "Подтвердить заявку", (1390, 985, 476, 62), bg=0x245166, fg=0x8ED8FF)
    page = builder.page("PageRemoteControl", "Пуск / Стоп", next_id, records)
    page = with_reset_operator_access(page, [b[0] for b in BUTTONS]+["RemoteConfirmButton"])
    return struct.pack("<qI", next_id+1, count+1)+raw[12:]+page


def build(source, dest):
    source, dest = Path(source), Path(dest)
    if dest.exists():
        raise FileExistsError(dest)
    for name, expected in SOURCE.items():
        if hashlib.sha256((source/name).read_bytes()).hexdigest() != expected:
            raise ValueError("Source differs: "+name)
    script, events = scripts((source/"Scripts/Scripts.ssc").read_bytes())
    updates = {"Scripts/Scripts.ssc": script,
               "Pages.spg": screen((source/"Pages.spg").read_bytes(), events),
               "Variables.svr": variables((source/"Variables.svr").read_bytes(), TAGS, WRITABLE)}
    shutil.copytree(source, dest)
    for name, data in updates.items():
        (dest/name).write_bytes(data)
    return {"addedVariables": len(TAGS), "writable": sorted(WRITABLE),
            "addedPage": "PageRemoteControl", "events": events,
            "nativeCompileObserved": False, "activated": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.dest), ensure_ascii=False, indent=2))

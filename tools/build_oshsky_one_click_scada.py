"""Add one-click Reset to a copy of Oshsky r8a. Keep remote start/stop untouched."""
import hashlib
import struct
from pathlib import Path

from build_oshsky_selective_scada import parse_scripts, pack, string
from test_oshsky_remote_scada_saved import normalized_pages


def once(src, old, new):
    if src.count(old) != 1:
        raise ValueError(f"Expected one occurrence: {old[:100]}")
    return src.replace(old, new)


def update_module(src):
    src = once(src, "ResetDraftClient, ResetActorLabel: string;", "ResetDraftClient, ResetDraftLabel, ResetActorLabel: string;\n  ResetDraftFault: Int64;")
    src = once(src, "ResetDraftClient:=''; ResetDraftUser:=-1;", "ResetDraftClient:=''; ResetDraftLabel:=''; ResetDraftFault:=0; ResetDraftUser:=-1;")
    src = once(src, "  if Code=0 then\n    if not ProcessWord('ResetInhibit'+IntToStr(Drive),Held) or (Held<>1) then Exit;", "  if Code=0 then Exit;")
    src = once(src, "ResetBaseTicket:=Ticket; ResetLocalTicket:=0; ResetDraftDrive:=Pump;",
               "ResetBaseTicket:=Ticket; ResetLocalTicket:=0; ResetDraftDrive:=Pump;\n  ResetDraftFault:=Code; ResetDraftLabel:=UserLabel;")
    src = once(src, "if (ResetDraftDrive<>0) then", "if not ResetHadLink or (ResetDraftDrive<>0) then")
    src = once(src, "if not ResetOwnFault(Integer(Drive),Code) or (Code<>Prior) then",
               "if not ResetOwnFault(Integer(Drive),Code) or (Code<>Prior) or (Code<>ResetDraftFault) then")
    src = once(src, "procedure OshRemoteClientConnected;\nbegin\n  RemoteForget;", "procedure OshRemoteClientConnected;\nbegin\n  ResetForget;\n  RemoteForget;")
    src = src.replace("Ожидается подтверждение оператора';", "Запрос принят';", 1)
    src = once(src, " / подтверждён оператором запрос ", " / адресный сброс, запрос ")
    src = once(src, "Подтвердите сверку состояния. Записи в ПЧ не будет", "Сверка состояния ПЧ")
    # Capture actor by value before the send consumes the intent.
    src = once(src, "var Phase, Source, Drive, Ticket, Prior, Reason: Int64; Who, Summary: string;",
               "var Phase, Source, Drive, Ticket, Prior, Reason, ActorID, OwnCode: Int64; Who, Summary, ActorClient, ActorName: string;")
    lines = []
    for i in range(1, 5):
        lines += [f"  StationReset{i}.Visible:=False;", f"  R3Reset{i}.Visible:=False;"]
    src = once(src, "begin\n  if not ResetLive(Phase,Source,Drive,Ticket,Prior,Reason) then\n  begin ResetForget;",
               "begin\n" + "\n".join(lines) + "\n  if not ResetLive(Phase,Source,Drive,Ticket,Prior,Reason) then\n  begin ResetForget;")
    pos = "  if Source=1 then Who:='панель'"
    lines = [
        "  if (ResetLocalTicket<>0) and (ResetDraftDrive<>0) then begin",
        "    ActorClient:=ResetDraftClient; ActorName:=ResetDraftLabel; ActorID:=ResetDraftUser;",
        "    OshResetConfirm(ActorClient,ActorName,ActorID);",
        "    ResetForget;",
        "  end;",
        "  if (ResetDraftDrive=0) and ((Phase=0) or (Phase=5) or (Phase=6) or (Phase=9)) then begin"]
    for i in range(1, 5):
        lines += [f"    StationReset{i}.Visible:=ResetOwnFault({i},OwnCode);", f"    R3Reset{i}.Visible:=StationReset{i}.Visible;"]
    src = once(src, pos, "\n".join(lines+["  end;"])+"\n"+pos)
    return src


def patch_scripts(raw):
    rows = parse_scripts(raw)
    for _,name,_,lines in rows:
        if name == "StationDiagnostics":
            raw = once(raw, pack(lines), pack(update_module("\n".join(lines)).split("\n")))
        elif name == "R3ResetConfirm_OnClick":
            raw = once(raw, pack(lines), pack(["begin", "end."]))
    assert len(parse_scripts(raw)) == len(rows)
    return raw


def object_record(raw, name):
    marker = b"\x04\x00" + string(name)
    at = raw.index(marker)
    body = at + len(marker)
    assert raw[body+62] == 3
    tail = body+150
    length = struct.unpack_from("<I", raw, tail)[0]*2
    end = tail+4+length+9
    return at, body, tail, end


def patch_pages(raw):
    page_lengths = [len(p) for p in normalized_pages(raw)]
    page_end = 12 + sum(page_lengths[:2])
    page_start = 12 + page_lengths[0]
    assert raw.startswith(string("PageProcess"), page_start)
    count_at = raw.index(b"\x04\x00"+string("UiMainBackground"), page_start, page_end)-4
    count = struct.unpack_from("<I", raw, count_at)[0]
    records = []
    for i in range(1,5):
        name = f"R3Reset{i}"
        at, body, tail, end = object_record(raw,name)
        props = bytearray(raw[body:tail])
        struct.pack_into("<4f",props,8,385+458*(i-1),290,90,33)
        struct.pack_into("<I",props,54,count+i-1)
        struct.pack_into("<I",props,116,2100000+4*i)
        props[29]=0
        records.append(b"\x04\x00"+string(f"StationReset{i}")+props+string("Reset",True)+raw[end-9:end])
    at, _, _, end = object_record(raw,"R3ResetConfirm")
    count_old = raw.index(b"\x04\x00"+string("R3Base"))-4
    out = bytearray(raw)
    struct.pack_into("<I",out,count_at,count+4)
    struct.pack_into("<I",out,count_old,struct.unpack_from("<I",out,count_old)[0]-1)
    del out[at:end]
    for i in range(4,0,-1):
        _, body, tail, end = object_record(bytes(out),f"R3Reset{i}")
        out[body+29]=0
        out[tail:end-9]=string(f"Reset ПЧ {i}",True)
    out[page_end:page_end]=b"".join(records)
    normalized_pages(bytes(out))
    return bytes(out)


def build(source, dest):
    import shutil
    src = {"Pages.spg": ("3f385278ef8e8e3a2e9e360320a090215efd113c4d35e31f98f141c1fc15bf3b", patch_pages),
           "Scripts/Scripts.ssc": ("2e143a537e6dd3232992f2c41e3e22d0f3f668b07126c10fbd50da86c262c2fc", patch_scripts)}
    files = {}
    for name,(digest,fn) in src.items():
        raw = (source/name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("Unexpected native base: "+name)
        files[name] = fn(raw)
    shutil.copytree(source,dest)
    for name,raw in files.items():
        (dest/name).write_bytes(raw)

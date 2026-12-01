"""Add the selective reset controls to a separate copy of the saved r4c."""
import hashlib
import json
from pathlib import Path
import shutil
import struct

from build_native_operator_console_01 import Builder, string
from build_oshsky_selective_opc import TAGS, WRITABLE
from patch_oshsky_scada_radio_reader import pack, parse_scripts
from verify_scada_variable_metadata_native import Layout

ROOT=Path(__file__).resolve().parents[1]
EXPECTED={
    "Pages.spg":"3aac79ccd5929a3e019d3edfa8475d4af6dad6e3d476f3c00967b96f263d7a09",
    "Variables.svr":"50fb57fcf3b86747bfef486df2771e29d7b2a5366d0a25a51da6e8010f45bdf6",
    "Scripts/Scripts.ssc":"4bc48fbe992c436c4d4ee0e35b707b688d301f28b9f7d588d8159fad940b30cb",
}
PUBLIC = [
    "procedure OshResetPrepare(Pump: Integer; const Client, UserLabel: string; UserID: Int64);",
    "procedure OshResetConfirm(const Client, UserLabel: string; UserID: Int64);",
    "procedure OshResetObserve;",
]


def once(raw,old,new):
    if raw.count(old)!=1:raise ValueError("Expected exactly one native insertion site")
    return raw.replace(old,new)


def variables(raw, tags=TAGS, writable=WRITABLE):
    records=Layout(raw).run().records
    first=next(v["start"] for v in records if v["name"]=="codex_Device1_MapVersion")
    count=struct.unpack_from("<I",raw,first-4)[0]
    if sum(v["start"]>=first for v in records)!=count or raw[records[-1]["end"]:]!=bytes(4):
        raise ValueError("Unexpected variable group layout")
    lookup={v["name"]:v for v in records}
    if lookup.keys() & tags.keys(): raise ValueError("Command items already exist")
    ident=struct.unpack_from("<q",raw)[0]
    if {v["id"] for v in records} & set(range(ident,ident+len(tags))):
        raise ValueError("Variable ID collision")
    pointer=max(struct.unpack_from("<I",raw,v["body"])[0] for v in records)+4
    additions=[]
    for i,name in enumerate(tags):
        old=lookup["PressureSP_Command" if name in writable else "Vfd1FreqRaw"]
        data=bytearray(raw[old["start"]:old["end"]])
        struct.pack_into("<qI",data,old["body"]-old["start"]-8,ident+i,pointer+i*4)
        data=once(bytes(data),string(old["name"]),string(name))
        data=once(data,string(old["address"],True),string("codex.Device1."+name,True))
        additions.append(data)
    end=records[-1]["end"]
    result=(struct.pack("<q",ident+len(tags))+raw[8:first-4]+struct.pack("<I",count+len(tags))
            +raw[first:end]+b"".join(additions)+raw[end:])
    after=Layout(result).run().records
    if [v["name"] for v in after]!=[v["name"] for v in records]+list(tags):
        raise ValueError("Variable round trip differs")
    for v in after[-len(tags):]:
        if not v["external"] or v["offset"] or v["scaling"] or v["address"]!="codex.Device1."+v["name"]:
            raise ValueError("Reset field binding differs")
    return result


RESET_BUTTONS = ("R3Reset1", "R3Reset2", "R3Reset3", "R3Reset4", "R3ResetConfirm")


def with_reset_operator_access(raw, names=RESET_BUTTONS):
    """Apply the native per-object Operator ACL to the five existing click targets."""
    inherited = struct.pack("<BI", 0, 0)
    # Editor 2.6.15, Object rights / Custom / Operator (ID 0) / Read and write.
    operator = struct.pack("<BIqB", 3, 1, 0, 0)
    events = set()
    for name in names:
        marker = struct.pack("<H", 4) + string(name)
        if raw.count(marker) != 1:
            raise ValueError(f"Expected one native text object named {name}")
        offset = raw.index(marker) + len(marker) + 62
        if raw.startswith(operator, offset):
            width = len(operator)
        elif raw.startswith(inherited, offset):
            width = len(inherited)
        else:
            raise ValueError(f"Unrecognised access policy on {name}")
        event_start = offset + width
        unused, click = struct.unpack_from("<qq", raw, event_start)
        if unused != -1 or click <= 0 or click in events:
            raise ValueError(f"Unexpected native events on {name}")
        events.add(click)
        if width == len(inherited):
            raw = raw[:offset] + operator + raw[event_start:]
    return raw


def screen(raw,ids):
    # PageR3Observation is the last page. Retain its twelve existing components,
    # eight navigation routes (including the enclosing station tab) and all click IDs.
    builder=Builder(json.loads((ROOT/"ui/native-console/catalog.json").read_text(encoding="utf8")))
    marker=struct.pack("<H",4)+string("R3Base")
    if raw.count(marker)!=1 or raw.count(string("PageR3Observation"))!=1:
        raise ValueError("The reviewed station observation page differs")
    at=raw.index(marker)-4
    if raw[at:at+4]!=struct.pack("<I",12):
        raise ValueError("Existing object count differs")
    builder.uid=1800000
    records=[]
    cards=[
        ("R3ResetStatus","Адресный сброс. Ожидание данных ПЛК",(54,913,1812,53),-1,0x203745)]
    for i in range(5):
        name="R3Reset"+str(i+1) if i<4 else "R3ResetConfirm"
        caption="Выбрать ПЧ "+str(i+1) if i<4 else "Подтвердить"
        cards.append((name,caption,(54+i*360,985,338 if i<4 else 372,62),ids[i],0x245166))
    for i,(name,caption,rect,event,bg) in enumerate(cards):
        if string(name) in raw: raise ValueError("Existing reset control "+name)
        record=bytearray(builder.text(name,caption,rect,.96,bg,0xEDF4FB,event))
        body=6+len(name)
        struct.pack_into("<I",record,body+54,12+i)
        if struct.unpack_from("<I",record,body+107)[0].to_bytes(4,"little") in raw:
            raise ValueError("New object identity already in use")
        records.append(record)
    result = raw[:at]+struct.pack("<I",12+len(records))+raw[at+4:]+b"".join(records)
    return with_reset_operator_access(result)


def scripts(raw):
    rows=parse_scripts(raw)
    start=struct.unpack_from("<q",raw)[0]
    ids=list(range(start,start+5))
    folder_len=struct.unpack_from("<I",raw,8)[0]
    at=12+folder_len+4
    if struct.unpack_from("<I",raw,at)[0]!=len(rows):raise ValueError("Unexpected script folder layout")
    out=bytearray(raw[:at+4])
    struct.pack_into("<q",out,0,start+5);struct.pack_into("<I",out,at,len(rows)+5)
    meta=next(h for _,n,h,_ in rows if n=="R3Open_OnClick")
    pas=(ROOT/"assets/scada/oshsky-ux-r4/OshskySelectiveReset.pas").read_text(encoding="utf8").rstrip()
    for ident,name,head,lines in rows:
        src="\n".join(lines)
        if name=="StationDiagnostics":
            src=once(src,"interface\n","interface\n"+"\n".join(PUBLIC)+"\n")
            # Declarations are placed in the module's declaration section;
            # procedures can then call its existing station/actor functions.
            split=pas.index("function ResetLive(")
            pos=src.index("implementation\n")+len("implementation\n")
            src=src[:pos]+pas[:split]+src[pos:]
            terminator=src.rfind("\nend.")
            if terminator<0:raise ValueError("Missing diagnostics module end")
            catalog=json.loads((ROOT/"assets/hmi/native-vfd-faults-r14/catalog.json").read_text(encoding="utf8"))["codes"]
            dictionary=("function ResetFaultText(Code: Int64): string;\nbegin\n  case Code of\n"
                        +"\n".join("    "+n+": Result:='"+t.replace("'","''")+"';" for n,t in catalog.items())
                        +"\n    else Result:='Расшифровки нет';\n  end;\nend;\n")
            body=once(pas[split:],"procedure OshResetObserve;",dictionary+"procedure OshResetObserve;")
            body=once(body,"  R3ResetStatus.Text:=Summary;","  if Prior>0 then Summary:=Summary+' / '+ResetFaultText(Prior);\n  R3ResetStatus.Text:=Summary;")
            src=src[:terminator]+"\n"+body+src[terminator:]
        elif name=="StationDiagnosticsTimer":
            src=once(src,"  StationRadioUpdate;","  StationRadioUpdate;\n  OshResetObserve;")
        out.extend(struct.pack("<q",ident)+string(name,True)+head+pack(src.split("\n")))
    for i,id_ in enumerate(ids):
        obj="R3Reset"+str(i+1) if i<4 else "R3ResetConfirm"
        call=("OshResetPrepare("+str(i+1)+",GetClientName,GetUserName,GetUserID)"
              if i<4 else "OshResetConfirm(GetClientName,GetUserName,GetUserID)")
        out.extend(struct.pack("<q",id_)+string(obj+"_OnClick",True)+meta+pack(["begin","  "+call+";","end."]))
    result=bytes(out)
    newrows=parse_scripts(result)
    if len(newrows)!=len(rows)+5 or [x[0] for x in newrows[-5:]]!=ids:raise ValueError("Native script round trip differs")
    return result,ids


def build(source,dest):
    source,dest=Path(source),Path(dest)
    originals={n:(source/n).read_bytes() for n in EXPECTED}
    if any(hashlib.sha256(v).hexdigest()!=EXPECTED[k] for k,v in originals.items()):
        raise ValueError("Expected the reviewed native r4c files")
    patched,ids=scripts(originals["Scripts/Scripts.ssc"])
    files={"Scripts/Scripts.ssc":patched, "Pages.spg":screen(originals["Pages.spg"],ids),
           "Variables.svr":variables(originals["Variables.svr"])}
    shutil.copytree(source,dest)
    for name,v in files.items():(dest/name).write_bytes(v)
    return {"newControls":6,"newClickEvents":5,"newVariables":len(TAGS)}

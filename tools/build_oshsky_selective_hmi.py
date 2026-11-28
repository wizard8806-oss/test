"""Install the two-stage four-drive reset on the saved native Faults page."""
import hashlib
from pathlib import Path
import re
import struct

from build_native_merge_r16 import GROUP, macro_mirrors
from build_oshsky_sound_transfer import address, transfer_record
from prepare_telemetry_hmi_r19 import replace_records
from skm_alarm_catalog import validate_alarm_catalog

ROOT = Path(__file__).resolve().parents[1]
BASES = {"3907c42a9f29bd341500e04fefa17a3f59b7457cfeb7ca1242629d67be318e67",
         "cd576175745d82c03391778fcfdc84058f9cf6193f5d3ee959f27df21451661d"}
TEXT = ["Нет свежей связи с ПЛК", "Адресный сброс — выберите ПЧ", "Ожидается подтверждение",
        "Ожидание канала ПЧ", "Команда отправлена", "Проверяется новый код ПЧ",
        "Сброс подтверждён", "Результат неизвестен", "Другая операция",
        "Условия сброса не выполнены", "Устаревшее подтверждение", "Время выбора истекло",
        "Изменилось состояние ПЧ", "Канал ПЧ занят", "Ответ ПЧ не подтверждён",
        "Нет ответа на команду", "Авария сохранилась", "Нет новой выборки ПЧ",
        "Потеряны данные ПЧ", "Нет подтверждённой свежей аварии", "Есть RUN или движение ПЧ",
        "Подтвердите сверку без команды ПЧ", "Свежий код 0. Доставка сброса не подтверждена",
        "Запрос оператора", "Ожидание ответа ПЛК на выбор", "Нет ответа ПЛК на выбор",
        "Подтверждение отправлено, ожидание ПЛК", "Нет ответа ПЛК на подтверждение"]


def word(n):
    return struct.pack(">I",n)


def qs(value):
    if value is None: return bytes.fromhex("ffffffff")
    data = value.encode("utf-16-be")
    return word(len(data))+data


def prop(raw,name):
    for match in re.finditer(rb"\x00\x00[\x00-\x20][\x00-\xff]",raw):
        count=int.from_bytes(match[0],"big")
        if not 45<=count<=8000: continue
        pos=match.end()
        values=[]
        try:
            for i in range(count):
                if pos+4>len(raw): raise ValueError
                size=int.from_bytes(raw[pos:pos+4],"big"); pos+=4
                if size==0xffffffff: value=None
                else:
                    if size%2 or size>10000 or pos+size>len(raw): raise ValueError
                    value=raw[pos:pos+size].decode("utf-16-be"); pos+=size
                values.append(value)
                if i==19 and value!=name: raise ValueError
            return match.start(),pos,values
        except (UnicodeError, ValueError):
            continue
    raise ValueError("Missing native property list "+name)


def record(raw,page,name):
    marks=sorted(raw.index(qs("Screen"+str(n))+b"\xff"*4) for n in range(1,26))
    start=raw.index(qs("Screen"+str(page))+b"\xff"*4)
    stop=next((x for x in marks if x>start),len(raw))
    at=raw.index(qs(name),start,stop)
    lo=list(GROUP.finditer(raw,start,at))[-1].start()
    nxt=GROUP.search(raw,at,stop); chunk=raw[lo:nxt.start() if nxt else stop]
    beg,end,values=prop(chunk,name)
    tail=end+17; size=int.from_bytes(chunk[tail:tail+4],"big")
    if not 0<size<=14: raise ValueError("Native object trailer differs")
    return lo,chunk[:tail+size+12],beg,end,values


def positioned(header,box,font):
    header=bytearray(header)
    x,y,width,height=box
    for m in re.finditer(bytes.fromhex("0001000f"),header):
        j=m.end();struct.pack_into(">4d",header,j,0,0,width,height);struct.pack_into(">2d",header,j+73,x,y)
    for m in re.finditer(bytes.fromhex("00010016"),header):
        struct.pack_into(">4d",header,m.end(),0,0,width,height)
    for m in re.finditer(re.escape(qs("mText")),header):struct.pack_into(">2d",header,m.end()+4,x,y)
    for m in re.finditer(re.escape(qs("Arial")),header):
        if header[m.end():m.end()+8]==struct.pack(">d",-1):
            struct.pack_into(">I",header,m.end()+8,font)
    return bytes(header)


def build(source):
    raw=Path(source).read_bytes()
    if hashlib.sha256(raw).hexdigest() not in BASES:raise ValueError("Expected r3m or its saved open buffer")
    old,mirror=macro_mirrors(raw)
    if old!=mirror or raw.count(old)!=2:raise ValueError("Macro mirrors differ")
    c=old[4:].decode("utf-16-be").replace("\r","")
    for a,b in ((2250,2269),(51400,51498),(54500,54521)):
        if any(qs(k+str(n)) in raw or re.search(r"\b"+str(n)+r"\b",c)
               for n in range(a,b) for k in ("LW","LB")):raise ValueError("Occupied panel memory")
    call="    OshFaultDisplay(p);"
    if c.count(call)!=1 or c.count("void Macro_main(IN *p)")!=1:raise ValueError("Unexpected r3m macro")
    extension=(ROOT/"assets/hmi/oshsky-cascade-r3/oshsky_selective_reset.c").read_text(encoding="utf8").rstrip()
    c=c.replace("void Macro_main(IN *p)",extension+"\n\nvoid Macro_main(IN *p)").replace(call,call+"\n    OshSelectiveReset(p);")
    newmacro=qs(c.replace("\n","\r\n"))
    changes=[(m.start(),old,newmacro) for m in re.finditer(re.escape(old),raw)]
    # Both native variable representations are required by the SK toolchain.
    at=raw.index(qs("AlarmWords")+qs("Batch 16-Bit Unsigned Int"))-4
    if raw[at:at+4]!=word(8):raise ValueError("Unexpected macro variable count")
    changes.append((at,word(8),word(9)))
    a=raw.index(qs("BootAck")+qs("16-Bit Unsigned Int"))
    row=(qs("OshResetStatus")+qs("Batch 16-Bit Unsigned Int")+qs("40")+qs("R")
         +address("R",3780)+bytes(4))
    changes.append((a,b"",row))
    packed="AlarmWords#".encode("utf-16-be");start=raw.index(packed)-4
    size=int.from_bytes(raw[start:start+4],"big")
    blob=raw[start:start+4+size];text=blob[4:].decode("utf-16-be")
    marker="BootAck#16-Bit Unsigned Int"
    if text.count(marker)!=1:raise ValueError("Missing packed BootAck")
    entry="OshResetStatus#Batch 16-Bit Unsigned Int#40#R#R#3780#0:Fatek FB Series:6#1#"
    changes.append((start,blob,qs(text.replace(marker,entry+marker))))
    # Keep the original single mute/BootAck transfer byte-for-byte.
    original=transfer_record()
    if raw.count(original)!=1:raise ValueError("Expected the single native R2553 action")
    new_transfers=[]
    for source_word,dest,trigger in ((54500,3790,2255),(54501,3791,2256)):
        t=original[1:].replace(address("LW",54210),address("LW",source_word))
        t=t.replace(address("R",2553),address("R",dest)).replace(address("LB",54210),address("LB",trigger))
        new_transfers.append(t)
    changes.append((raw.index(original),original,bytes([3])+original[1:]+b"".join(new_transfers)))

    def make(pg,name,uid,box,font,transform):
        _,obj,a,z,oldv=record(raw,pg,name)
        header=positioned(obj[:a],box,font)
        body=transform(oldv.copy())
        newname=re.sub(r"\d+$",str(uid),name)
        if qs(newname) in raw:raise ValueError("Duplicate native identity "+newname)
        body=[newname if v==name else v for v in body]
        tail=obj[z:]
        old_ord=str(int(struct.unpack(">d",tail[-8:])[0]))
        tail=tail[:-8].replace(qs(old_ord),qs(str(uid)))+struct.pack(">d",uid)
        return (header+word(len(body))+b"".join(qs(v) for v in body)+tail).replace(qs(name),qs(newname))

    footer=record(raw,24,"Text63205")
    lo,obj,a,z,v=footer
    # Keep the previous age explanation between heading and column titles.
    short="Возраст — с последнего ответа ПЧ"
    text=obj[a:].replace(qs(v[39]),qs(short))
    changes.append((lo,obj,(positioned(obj[:a],(16,51,460,21),15)+text).replace(qs(v[39]),qs(short))))
    always=v[2]
    extra=[]
    for i in range(5):
        label="Выбрать ПЧ "+str(i+1) if i<4 else "Подтвердить"
        def button(v):
            v=[s.replace("LB800#",f"LB{2250+i}#").replace("#800#LB#",f"#{2250+i}#LB#")
               .replace("LB803#",f"LB{2260+i}#").replace("#803#LB#",f"#{2260+i}#LB#")
               .replace("LB800",f"LB{2250+i}").replace("Отключить звук",label) if s else s for s in v]
            return v
        b=make(9,"BB18004",64810+i,(12+190*i,508,182 if i<4 else 238,35),16,button)
        extra.append(b.replace(qs("Отключить звук"),qs(label)))
    def status(reg,labels,box,uid,dest=extra):
        def update(v):
            v=v[:80];v[2]=always;v[22]="LW"+str(reg);v[23]=f"LW{reg}#0#1#100#{reg}#LW#1#"
            v[24]=str(len(labels))
            for _ in labels:v+=["0","38+52+63","38+52+63","38+52+63"]
            v+=["0"]
            for _ in labels:v+=["244+247+248","0","14"]
            for label in labels:
                for _ in range(5):v+=["14",label,"Arial"]
            return v
        dest.append(make(24,"MD64009",uid,box,16,update))
    status(54502,["ПЧ —","ПЧ 1","ПЧ 2","ПЧ 3","ПЧ 4"],(12,477,80,27),64820)
    status(54503,["","Панель","SCADA"],(98,477,90,27),64821)
    status(54505,TEXT,(197,477,560,27),64822)
    def code_label(v):
        return [s.replace("Возраст отсчитывается от принятого ответа этого привода.","Исх. код") if s else s for s in v]
    label=make(24,"Text63205",64823,(764,477,125,27),15,code_label)
    extra.append(label.replace(qs(v[39]),qs("Исх. код")))
    def number(v):
        v[48]="LW54504";v[49]="LW54504#0#1#100#54504#LW#1#";v[51]="14"
        v[2]=v[2].replace("LB2164","LB2265").replace("#2164#LB#","#2265#LB#")
        return v
    extra.append(make(24,"ND63018",64824,(893,477,116,27),16,number))
    def description(v):
        v[22]="LW54506";v[23]="LW54506#0#1#100#54506#LW#1#"
        v[2]=v[2].replace("LB2204","LB2265").replace("#2204#LB#","#2265#LB#")
        return v
    extra.append(make(24,"MD64009",64825,(492,50,516,24),16,description))
    history=[]
    status(54512,["","ПЧ 1","ПЧ 2","ПЧ 3","ПЧ 4"],(10,510,64,30),64830,history)
    status(54511,["","Панель","SCADA"],(75,510,75,30),64831,history)
    compact=TEXT.copy()
    compact[0]=""
    compact[19]="Нет свежей аварии ПЧ"
    compact[21]="Сверка без команды ПЧ"
    compact[22]="Код 0, доставка не подтверждена"
    status(54513,compact,(151,510,305,30),64832,history)
    def caption(uid,x,width,value):
        def update(values):
            values[39]=value
            return values
        obj=make(24,"Text63205",uid,(x,510,width,30),14,update)
        history.append(obj.replace(qs(v[39]),qs(value)))
    def hist_number(reg,uid,x,width):
        def update(values):
            values[48]=f"LW{reg}"; values[49]=f"LW{reg}#0#1#100#{reg}#LW#1#"
            values[51]="14"
            values[2]=values[2].replace("LB2164","LB2268").replace("#2164#LB#","#2268#LB#")
            return values
        history.append(make(24,"ND63018",uid,(x,510,width,30),14,update))
    caption(64833,457,40,"Код")
    hist_number(54514,64834,499,46)
    for reg,uid,x,width in ((54517,64835,552,30),(54516,64836,592,30),
                            (54515,64837,634,44),(54518,64838,688,30),
                            (54519,64839,730,30),(54520,64840,772,30)):
        hist_number(reg,uid,x,width)
    for uid,x,value in ((64841,582,"."),(64842,624,"."),(64843,720,":"),(64844,762,":")):
        caption(uid,x,10,value)
    def previous(values):
        values[10]="LW51400#0#1#100#51400#LW#1#"
        values[13]="27429"
        return [s.replace("LB800","LB2257").replace("#800#LB#","#2257#LB#")
                .replace("LB803","LB2267").replace("#803#LB#","#2267#LB#")
                .replace("Отключить звук","Ранее") if s else s for s in values]
    nav=make(9,"BB18004",64845,(828,508,180,35),16,previous)
    history.append(nav.replace(qs("Отключить звук"),qs("Ранее")))
    for page,items in ((24,extra),(25,history)):
        screen=qs("Screen"+str(page))
        a=raw.index(screen+b"\xff"*4)+len(screen)+4
        oldcount=raw[a:a+4]
        changes.append((a,oldcount,word(int.from_bytes(oldcount,"big")+len(items))+b"".join(items)))
    result=replace_records(raw,changes)
    if tuple(macro_mirrors(result))!=(newmacro,newmacro) or validate_alarm_catalog(raw)["names"]!=validate_alarm_catalog(result)["names"]:
        raise ValueError("Unexpected alarm/macro changes")
    return result


if __name__=="__main__":
    import argparse
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source",type=Path);ap.add_argument("output",type=Path)
    args=ap.parse_args()
    out=build(args.source)
    with args.output.open("xb") as f:f.write(out)

"""Read-only, source-locked instruction and writer audit of native Oshsky r1j.

Full native dumps remain private. Covers saved bytecode, initialized bus-table
pointer closure and optional saved HMI/SCADA/OPC endpoints. Physical wiring,
uninitialized control flow and arbitrary external programs remain outside scope.
No PLC communication, native execution or download is performed here.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
from build_cascade_r10 import r, d
from build_oshsky_cascade_r3 import network_inventory
from build_oshsky_remote_control import program, LOCAL_AUTO_RELEASE

SOURCE = "57d6bfdffde669cc2fe2969957146aed1581fac9b53a14f4f26e4c902e081fb3"
SIZES = {0xf47f:4,0xf67f:4,0xf4ac:3,0xf5ac:3,0xf4ad:4,
         0xf462:4,0xf464:4,0xf662:4,0xf664:4,0xf666:4,0xf668:4,
         0xf6c6:4,0xf663:7,0xf46b:6,0xf66a:4,0xf4ce:4,
         0xfd81:3,0xf31b:3,0xf517:6,0xf096:2}
STRUCTURAL = {0xe000,0xe200,0xee82,
              0xe422,0xe424,0xe425,0xe426,0xe428,0xe42c,0xe42d,
              0xe442,0xe443,0xe444,0xe445,0xe446,0xe447,0xe448,
              0xe449,0xe44a,0xe44c,0xe44d,0xe462,0xe464,0xe465,
              0xe466,0xe467,0xe468,0xe469,0xe46a,0xe46d,0xe482,
              0xe483,0xe484,0xe485,0xe487,0xe488,0xe489,0xe48a,
              0xe4a2,0xe4a3,0xe4a5,0xe4a8,0xe4aa,0xe4c8,0xe4e8,0xe508}
# Native formatter independently labels these as R4043/44/45/47.
SYSTEM_WORDS = {0x296,0x298,0x29a,0x29e}
PROTECTED = {*(r(n) for n in range(3640,3650)), d(3605), d(3606)}

def decode(code):
    if len(code)%2:
        raise ValueError("Odd bytecode")
    words = struct.unpack(">"+str(len(code)//2)+"H", code)
    out, pos = [], 0
    while pos < len(words):
        op = words[pos]
        if op in SIZES:
            size = SIZES[op]
        elif op in STRUCTURAL or op>>12 in (0,1,4,5,6,7,8,9,10,11,12):
            size = 1
        else:
            raise ValueError(f"Unreviewed instruction 0x{op:04x} at word{pos}")
        if pos+size > len(words):
            raise ValueError(f"Truncated instruction 0x{op:04x} at word{pos}")
        out.append(dict(offset=pos,opcode=op,args=list(words[pos+1:pos+size])))
        pos += size
    return out

def writes(instructions):
    out = []
    def add(ins, start, count=1, kind="word"):
        if count < 1:
            raise ValueError("Invalid effect width")
        if kind=="word" and not (start%2==0 and
                (0xa00<=start<0x6000 or start in SYSTEM_WORDS)):
            raise ValueError(f"Unreviewed destination/alias 0x{start:04x}")
        out.append(dict(offset=ins["offset"],opcode=ins["opcode"],
                        start=start,count=count,kind=kind))
    for ins in instructions:
        op, a = ins["opcode"], ins["args"]
        if op in (0xf4ac,0xf5ac):
            add(ins,a[1])
        elif op==0xf4ad:
            if a[0]!=0:
                raise ValueError("Unreviewed double-MOV addressing")
            add(ins,a[2],2)
        elif op in (0xf462,0xf464,0xf662,0xf664,0xf666,0xf668,0xf6c6):
            add(ins,a[2],2 if op in (0xf666,0xf668) else 1)
        elif op==0xf663:
            if any(a[i] for i in (0,1,3)):
                raise ValueError("Unreviewed double-ADD addressing")
            add(ins,a[5],2)
        elif op==0xf46b:
            if any(a[i] for i in (0,1,3)):
                raise ValueError("Unreviewed double-CMP addressing")
        elif op==0xf4ce:
            add(ins,a[1],a[2]+1)
        elif op==0xf096:
            add(ins,a[0])
        elif op==0xf31b:
            # FBs instruction manual FUN150: eight consecutive WR words.
            add(ins,a[1],8)
        elif op==0xf517:
            # Conservative effect includes SR8, output, PR7 and WR7.
            for start,count in zip(a[1:],(8,1,7,7)):
                add(ins,start,count)
        elif op==0xfd81:
            if not (0x390<=a[1]<0x590 and a[1]%2==0):
                raise ValueError("Unreviewed timer destination")
            add(ins,a[1],1,"timer")
        elif op>>12 in (0,1,12) and op!=0xc400:
            add(ins,op&4095,1,"bit")
    return out

def overlaps(effect, targets):
    step = 2 if effect["kind"] in ("word","timer") else 1
    return any(effect["start"]<=v<effect["start"]+step*effect["count"]
               for v in targets)

def possible_values(address, seed, definitions, trail=()):
    if address in trail:
        return None
    values = set(seed.get(address, set()))
    producers = definitions.get(address, [])
    if not producers and not values:
        return None
    for kind,value in producers:
        if kind=="unknown":
            return None
        found = ({value} if kind=="const" else
                 possible_values(value,seed,definitions,trail+(address,)))
        if found is None:
            return None
        values |= found
    return values

def master_tables(records):
    import re
    tables = {}
    for kind,body,_ in records:
        if kind!=0x1015:
            continue
        n=int.from_bytes(body[:2],"little")
        if not 2<=n<=128:
            continue
        reg=re.search(rb"R[0-9]+\x00",body[2+n:2+n+40])
        if not reg:
            continue
        copies=[]
        for off in range(len(body)-4):
            if body[off:off+2]!=b"\x50\xa5":
                continue
            rows,cols=body[off+2:off+4]
            if cols!=7 or not rows or off+4+rows*14>len(body):
                continue
            vals=struct.unpack_from("<"+"H"*rows*7,body,off+4)
            copies.append([list(vals[i*7:(i+1)*7]) for i in range(rows)])
        if copies:
            if len(copies)!=2 or copies[0]!=copies[1]:
                raise ValueError("Master table copies disagree")
            tables[reg[0].rstrip(b"\0").decode()]=copies[0]
    if set(tables)!={"R5000","R5200","R5400","R5600","R5800",
                     "R6000","R6200","R6400","R6600"}:
        raise ValueError("Master table inventory differs")
    return tables

def bus_audit(codes, records, *, include_sources=False):
    from collections import defaultdict
    tables=master_tables(records)
    seed={}
    for name,rows in tables.items():
        start=0x2800+2*(int(name[1:])-5000)
        data=[0xa550,0x700+len(rows)]+[v for row in rows for v in row]
        seed.update({start+2*i:{value} for i,value in enumerate(data)})
    definitions=defaultdict(list)
    workers=[]
    keys=list(codes)
    copy_key=next(k for k in keys if k.startswith("65.K32 |"))
    clamp_key=next(k for k in keys if k.startswith("65.K32A |"))
    # Both rungs have the same unchanged M908 gate. The immediate header clamp
    # directly follows the block copy before any consumer can execute.
    if (keys.index(clamp_key)!=keys.index(copy_key)+1 or
            codes[copy_key]!=bytes.fromhex("4b9cf4ce316045780010") or
            codes[clamp_key]!=bytes.fromhex("4b9cf5ac0701457a")):
        raise ValueError("Single-packet header dominance needs review")
    for label,body in codes.items():
        for ins in decode(body):
            op,a=ins["opcode"],ins["args"]
            if op==0xf31b:
                workers.append((label,*a))
            for effect in writes([ins]):
                if effect["kind"]!="word":
                    continue
                for j in range(effect["count"]):
                    dst=effect["start"]+2*j
                    if op==0xf5ac:
                        expr=("const",a[0])
                    elif op==0xf4ac:
                        expr=("copy",a[0]+2*j)
                    elif op==0xf4ad:
                        expr=("copy",a[1]+2*j)
                    elif op==0xf4ce:
                        expr=("copy",a[0]+2*j)
                    else:
                        expr=("unknown",label)
                    if label==clamp_key and dst==d(701):
                        definitions[dst]=[expr]
                    else:
                        definitions[dst].append(expr)
    def ranges(operation=1, descriptor_words=None):
        result=[]
        for label,sr,wr in workers:
            magic=possible_values(sr,seed,definitions)
            headers=possible_values(sr+2,seed,definitions)
            if magic!={0xa550} or not headers or any(h>>8!=7 or not 1<=h&255<=18 for h in headers):
                raise ValueError("Unresolved communication header: "+label)
            slots = max(h&255 for h in headers)
            if descriptor_words is not None:
                descriptor_words[label] = 2 + 7*slots
            for slot in range(slots):
                fields=[possible_values(sr+2*(2+7*slot+k),seed,definitions)
                        for k in (1,2,3,4)]
                if any(v is None for v in fields):
                    raise ValueError("Unresolved pointer: "+label+" slot"+str(slot))
                ops,counts,types,locals=fields
                if not ops<={1,3} or not types<={12,13} or not all(1<=n<=128 for n in counts):
                    raise ValueError("Unreviewed descriptor fields: "+label)
                if operation not in ops:
                    continue
                for typ in types:
                    for local in locals:
                        count=max(counts)
                        limit=3840 if typ==12 else 4096
                        if local+count>limit:
                            kind = "Receive" if operation == 1 else "Transmit"
                            raise ValueError(kind + " range leaves general register bank")
                        result.append(dict(label=label,slot=slot,
                            kind="word",type=typ,reference=local,
                            start=(0xa00 if typ==12 else 0x4000)+2*local,count=count))
        return result
    receive=ranges()
    # Bus-supplied values are unknown; propagate them before checking whether
    # a later descriptor could become a bus-controlled pointer.
    for row in receive:
        for j in range(row["count"]):
            definitions[row["start"]+2*j].append(("unknown","bus receive"))
    closed=ranges()
    if receive!=closed:
        raise ValueError("Receive-pointer closure changed")
    extra = {}
    if include_sources:
        # After closing receive effects, include all possible local FC06 sources
        # and the used header + rows. Do not treat bus data as write-only.
        widths = {}
        extra.update(transmitRanges=ranges(3, widths), descriptorWords=widths)
    return dict(romTableCount=len(tables),workerCount=len(workers),
                receiveRanges=closed,unresolvedPointers=[],
                unexpectedReceiveWriters=[x for x in closed if overlaps(x,PROTECTED)],
                headerDominance=[copy_key,clamp_key],
                initializedDescriptorClosure=True,
                coldRetainControlFlowStillRequiresHardware=True, **extra)

def audit(path):
    before = path.read_bytes()
    if hashlib.sha256(before).hexdigest()!=SOURCE:
        raise ValueError("Expected the reviewed saved native r1j")
    part,rows,codes,bounds = network_inventory(before)
    expected = {label.split(" | ")[0]:body
                for label,body in program(compact_boot_mailboxes=True)}
    if {k:v for k,v in codes.items() if k.startswith("65.CMD")}!=expected:
        raise ValueError("Command service differs from reviewed generator")
    if codes.get("30.CMDL001")!=LOCAL_AUTO_RELEASE:
        raise ValueError("Local STOP release differs")
    hits,unexpected,workers,blocks = [],[],[],[]
    total = 0
    for label,body in codes.items():
        decoded = decode(body)
        total += len(decoded)
        effects = writes(decoded)
        for ins in decoded:
            if ins["opcode"]==0xf31b:
                workers.append(dict(label=label,SR=ins["args"][0],WR=ins["args"][1]))
            if ins["opcode"]==0xf4ce:
                blocks.append(dict(label=label,source=ins["args"][0],
                                   start=ins["args"][1],count=ins["args"][2]+1))
        for effect in effects:
            targets = (PROTECTED if effect["kind"]=="word" else
                       {0x390+2*127} if effect["kind"]=="timer" else
                       {0x810+n for n in range(1895,1912)})
            if overlaps(effect, targets):
                record = dict(label=label,**effect)
                hits.append(record)
                if not label.startswith("65.CMD") and label!="30.CMDL001":
                    unexpected.append(record)
    bus=bus_audit(codes,part["records"])
    if path.read_bytes()!=before:
        raise ValueError("Source changed")
    return dict(source=str(path),sha256=SOURCE,sourceUnchanged=True,
                networkCount=len(codes),instructionCount=total,
                allExecutableWordsDecoded=True,protectedLocalWriters=hits,
                unexpectedLocalWriters=unexpected,blockTransfers=blocks,
                modbusWorkers=workers,commandBodiesExact=True,
                localStopBodyExact=True,
                bus=bus,busTableDataflowPending=False,externalWritersPending=True,
                nativeOrHardwareVerificationPerformed=False)

def audit_external(hmi,scada,opc):
    import re
    from build_native_merge_r16 import macro_mirrors
    from build_oshsky_sound_transfer import address
    from skm_alarm_catalog import qs
    from verify_oshsky_reset_hmi_words import verify
    from verify_scada_variable_metadata_native import Layout
    from patch_oshsky_scada_radio_reader import parse_scripts
    from build_oshsky_selective_opc import tags_at
    from build_oshsky_remote_opc import validate_remote_tags
    from build_oshsky_remote_scada import TAGS
    raw=hmi.read_bytes()
    if hashlib.sha256(raw).hexdigest()!="1cd44582566411627aed6ad2bcd4bb6f799299b76b84768f10885f25b5b0f85a":
        raise ValueError("Review a different HMI before auditing")
    entry=(qs("OshRemoteStatus")+qs("Batch 16-Bit Unsigned Int")+qs("20")
           +qs("R")+address("R",3640)+bytes(4))
    if raw.count(entry)!=1:
        raise ValueError("Expected the native read-only10-word batch")
    first,second=macro_mirrors(raw)
    if first!=second:
        raise ValueError("Macro mirrors differ")
    text=first[4:].decode("utf-16-be").replace("\r","")
    if re.search(r"OshRemoteStatus\s*\[[^]]+\]\s*(?:=(?!=)|[+*/-]=|\+\+|--)",text):
        raise ValueError("Read batch is assigned by the macro")
    references={}
    for kind,regs in (("R",range(3640,3650)),("D",(3605,3606)),
                      ("M",range(1895,1912)),("T",(127,))):
        for reg in regs:
            count=raw.count(qs(kind+str(reg)))
            if count:
                references[kind+str(reg)]=count
    if references!={"R3640":1} or any(raw.count(qs(k)) for k in ("WM","WT","WC","WS","WX","WY")):
        raise ValueError("Additional protected address/alias needs review")
    verify(raw)  # Exactly the known mute and two one-WORD reset transfers.
    tags=tags_at(opc)
    validate_remote_tags(tags)
    variables={v["name"]:v for v in Layout((scada/"Variables.svr").read_bytes()).run().records}
    for name in TAGS:
        if not variables[name]["external"] or variables[name]["address"]!="codex.Device1."+name:
            raise ValueError("SCADA binding differs: "+name)
    compiled=hashlib.sha256((scada/"Scripts/Compiled/program.exs").read_bytes()).hexdigest()
    if compiled!="a3f04cf82c348cac2c888f4e1e2b1aeab24deefb4a0c0a23aa19ea4b859fb80c":
        raise ValueError("Accepted native compiled SCADA differs")
    rows=parse_scripts((scada/"Scripts/Scripts.ssc").read_bytes())
    diag="\n".join(next(x[3] for x in rows if x[1]=="StationDiagnostics"))
    writer=re.search(r"(?ms)^function RemoteWrite\(.*?^end;",diag)
    if not writer or "if (Item<>'RemotePrepare') and (Item<>'RemoteConfirm') then Exit;" not in writer[0]:
        raise ValueError("SCADA write whitelist differs")
    return dict(hmiSHA256=hashlib.sha256(raw).hexdigest(),macroMirrorsExact=True,
                hmiReadOnlyBatchBytes=20,hmiReadOnlyBatchStart=3640,
                protectedDescriptors=references,wordBitAliasesAbsent=True,
                knownOneWordTransfersVerified=True,scadaCompiledSHA256=compiled,
                remoteBindingsMatched=10,remoteWriteWhitelist=["RemotePrepare","RemoteConfirm"],
                opcSHA256=hashlib.sha256(opc.read_bytes()).hexdigest(),
                opcWritesOnlyPrepareAndConfirmInProtectedRange=True,
                scope="Saved reviewed PLC/HMI/SCADA/OPC files; arbitrary external programs and physical wiring are outside this static audit")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path)
    p.add_argument("output",type=Path)
    p.add_argument("--hmi",type=Path)
    p.add_argument("--scada",type=Path)
    p.add_argument("--opc",type=Path)
    a=p.parse_args()
    if a.output.exists() or a.output.resolve()==a.source.resolve():
        p.error("New report required")
    result=audit(a.source)
    if any((a.hmi,a.scada,a.opc)):
        if not all((a.hmi,a.scada,a.opc)):
            p.error("All three external paths are required")
        result["external"]=audit_external(a.hmi,a.scada,a.opc)
        result["externalWritersPending"]=False
    a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print("Decoded",result["networkCount"],"networks;",len(result["unexpectedLocalWriters"]),"unexpected local writers")

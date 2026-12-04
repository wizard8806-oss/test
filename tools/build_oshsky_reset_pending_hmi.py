"""Show pending Reset on Main immediately after a local tap. No new PLC writes."""
import hashlib
from pathlib import Path
import re
import struct
from build_oshsky_selective_hmi import macro_mirrors, positioned, qs, record, word
from prepare_telemetry_hmi_r19 import replace_records

BASE = '8b8554e867432abcba6e02c1885a18127063e2aba5d25d8684beddf97f6e4cd0'
FEEDBACK = """    for (i=0u;i<4u;++i) {
        LocalBit[2280+i]=online && ((pickedDrive==i+1u && (pending==24u || pending==26u))
            || (drive==i+1u && (phase==1u || phase==2u || phase==3u || phase==4u ||
                phase==7u || phase==8u || phase==10u || phase==11u || phase==12u)));
        LocalBit[2284+i]=LocalBit[2160+i] && !LocalBit[2280+i];
    }
"""


def build(raw):
    if hashlib.sha256(raw).hexdigest()!=BASE:
        raise ValueError('Expected saved diagnostic r1j')
    old,mirror=macro_mirrors(raw)
    assert old==mirror and raw.count(old)==2
    source=old[4:].decode('utf-16-be').replace('\r','')
    start=source.index('static void OshSelectiveReset(')
    end=source.index('\n}',start)
    assert '    previousLink=online;' in source[start:end]
    updated=source[:start]+source[start:end].replace('    previousLink=online;',FEEDBACK+'    previousLink=online;')+source[end:]
    macro=qs(updated.replace('\n','\r\n'))
    changes=[(m.start(),old,macro) for m in re.finditer(re.escape(old),raw)]
    overlays=[]
    for i in range(4):
        at,obj,b,e,values=record(raw,1,'BB'+str(65101+i))
        gate=values[2]
        def visible(n):
            return gate.replace('LB'+str(2160+i),'LB'+str(n)).replace('#'+str(2160+i)+'#LB','#'+str(n)+'#LB')
        assert gate!=visible(2284+i) and obj.count(qs(gate))==1
        changes.append((at,obj,obj.replace(qs(gate),qs(visible(2284+i)))))
        pos=obj.index(bytes.fromhex('0001000f'))+4
        _,_,width,height=struct.unpack_from('>4d',obj,pos)
        x,y=struct.unpack_from('>2d',obj,pos+73)
        uid=65261+i
        # Clone the proved Main button rendering. The waiting face uses only
        # an unconsumed local bit and has no mapping to a PLC transfer.
        newname='BB'+str(uid)
        assert qs(newname) not in raw
        header=positioned(obj[:b],(x-35,y,width+35,height),14)
        body=values.copy()
        body[2]=visible(2280+i)
        wait='Сброс…'
        def inert(v):
            if v is None:return v
            return (v.replace(values[19],newname).replace('Reset',wait)
                    .replace('LB'+str(2250+i),'LB'+str(2290+i))
                    .replace('#'+str(2250+i)+'#LB','#'+str(2290+i)+'#LB'))
        body=[inert(v) for v in body]
        tail=obj[e:]
        prev=str(int(struct.unpack('>d',tail[-8:])[0]))
        tail=tail[:-8].replace(qs(prev),qs(str(uid)))+struct.pack('>d',uid)
        badge=(header+word(len(body))+b''.join(qs(v) for v in body)+tail)
        badge=badge.replace(qs('Reset'),qs(wait)).replace(qs(values[19]),qs(newname))
        assert qs('LB'+str(2250+i)) not in badge
        overlays.append(badge)
    mark=qs('Screen1')+b'\xff'*4
    pos=raw.index(mark)+len(mark)
    count=raw[pos:pos+4]
    changes.append((pos,count,word(int.from_bytes(count,'big')+4)+b''.join(overlays)))
    result=replace_records(raw,changes)
    assert tuple(macro_mirrors(result))==(macro,macro)
    for i in range(4):
        assert ('LB'+str(2280+i)+'#') in record(result,1,'BB'+str(65261+i))[4][2]
    return result



if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    content = build(args.source.read_bytes())
    with args.output.open('xb') as stream:
        stream.write(content)

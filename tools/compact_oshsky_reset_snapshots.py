"""Share two adjacent, byte-identical fault snapshot payloads in the complete r1l ladder."""
import hashlib
import struct

from build_cascade_r10 import d, w
from build_oshsky_cascade_r3 import assemble, network_inventory, u16

R1L = '9635f8366e6b29836b899b5b584960068bb022ada4a6dfe33ea44c5414b316fc'
STAGE = d(2400)


def compact_snapshots(raw):
    if hashlib.sha256(raw).hexdigest() != R1L:
        raise ValueError('Expected saved r1l')
    part, rows, code, bounds = network_inventory(raw)
    words = struct.unpack('>' + str((u16(part['image'], 270)-512)//2) + 'H',
                          part['image'][512:u16(part['image'], 270)])
    used = set(words)
    for i, op in enumerate(words[:-3]):
        if op == 0xf4ce:
            for base in words[i+1:i+3]:
                used.update(range(base, base + 2*(words[i+3]+1), 2))
    block = set(range(STAGE, STAGE + 150, 2))
    if block & used:
        raise ValueError('Snapshot workspace overlaps an operand or block transfer')
    def key(n):
        return f'95.SD{n:04d}'
    group1, group2 = [[key(i+j) for j in range(107)] for i in (180, 291)]
    for group in (group1, group2):
        assert all(bounds[a][1] == bounds[b][0] for a, b in zip(group, group[1:]))
    # The intervening counter increment and capture metadata have no effect on
    # source operands of the common payload. Prove the exact intervening code.
    gap = b''.join(code[k] for k in sorted(code, key=lambda k: bounds[k][0])
                   if bounds[group1[-1]][1] <= bounds[k][0] < bounds[group2[0]][0])
    assert gap.hex() == ('f67f0015230a0001c4008fe764009fe7f462230423082304'
                         'f67f0015230a0001f4ac230424904fe8f5ac0000230a'
                         '4e6d8e51f67f00241cc40004f67f002125300000f5ac0001230a'
                         'f67f0015230a0001cf76')
    assert code[key(179)].startswith(w(0x4e6d,0x8e51))
    edits, initialized = {}, set()
    first, second = 0x2492, 0x2532
    for a,b in zip(group1,group2):
        v, z = code[a],code[b]
        assert v[:-2] == z[:-2] and v[:2] == w(0x4f76)
        dst, = struct.unpack('>H',v[-2:])
        offset = dst-first
        assert offset%2==0 and 0<=offset<150 and z[-2:]==w(second+offset)
        op, val = struct.unpack('>HH',v[-6:-2])
        assert op in (0xf5ac,0xf4ac)
        if op==0xf4ac:
            assert val not in (0x2304,0x2490,0x230a)
            assert not any(base<=val<base+150 for base in (first,second,STAGE))
        if len(v)==8:
            initialized.add(offset)
        else:
            assert len(v)==10 and offset in initialized and v[2]>>4 in (8,9)
        edits[a]=w(0x4e6d)+v[2:-2]+w(STAGE+offset)
    assert initialized==set(range(0,150,2))
    drop={bounds[k][0] for k in group2[1:]}
    records=b''.join(rec for _,_,rec in part['records'])
    assert raw.endswith(records)
    kept=bytearray()
    for kind,body,record in part['records']:
        if kind==0x1001 and u16(body,0) in drop:
            raise ValueError('Unexpected metadata in shared snapshot')
        if kind!=0x1002 or u16(body,0) not in drop:
            kept.extend(record)
    joined=raw[:-len(records)]+kept
    part,rows,code,bounds=network_inventory(joined)
    # FUN103 stores the inclusive end index, so 74 copies exactly 75 words.
    edits[group2[0]]=w(0x4f76,0xf4ce,STAGE,second,74)
    before={key(287):[('95.SDX1 | SAVE_FIRST_FRAME',w(0x4f76,0xf4ce,STAGE,first,74))]}
    result,_,delta,free=assemble(joined,part,rows,code,bounds,edits,before)
    return result, -delta//2, free//2

def compact_adjacent_copies(raw):
    """Use BMOV only for adjacent, disjoint, equally enabled diagnostic copies."""
    part, rows, code, bounds = network_inventory(raw)
    runs = []
    for key in sorted(bounds, key=lambda k: bounds[k][0]):
        z = code[key]
        if (not key.startswith(('95.SD','95.S0','96.AR')) or len(z)!=8
                or z[2:4]!=w(0xf4ac) or z[0]>>4 != 4):
            continue
        gate, _, src, dst = struct.unpack('>4H', z)
        same_run = (runs and bounds[runs[-1][-1][0]][1]==bounds[key][0]
                    and runs[-1][-1][1:]==(gate,src-2,dst-2))
        if not same_run:
            runs.append([])
        runs[-1].append((key,gate,src,dst))
    edits,drop={},set()
    for run in runs:
        key,gate,src,dst=run[0]
        count=len(run)
        if count<2 or abs(src-dst)<count*2:
            continue
        if min(src,dst)<0xa00 or max(src,dst)+count*2>0x8000:
            continue
        edits[key]=w(gate,0xf4ce,src,dst,count-1)
        drop.update(bounds[k][0] for k,*_ in run[1:])
    records=b''.join(rec for _,_,rec in part['records'])
    assert raw.endswith(records)
    keep=[]
    for kind,body,rec in part['records']:
        if kind==0x1001 and u16(body,0) in drop:
            raise ValueError('An intermediate diagnostic move has external metadata')
        if kind!=0x1002 or u16(body,0) not in drop:
            keep.append(rec)
    joined=raw[:-len(records)]+b''.join(keep)
    return assemble(joined,*network_inventory(joined),edits,{})[0]

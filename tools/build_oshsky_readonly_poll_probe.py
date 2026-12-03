"""Fixed three-request FC03 TEST_ONLY probe, with no outputs or drive writes."""
import argparse
import hashlib
from pathlib import Path
from build_cascade_r10 import add,bit,cmp,mov,r,w
from build_drive_reset_r15 import bit as contact,timer
from build_oshsky_reset_wire_receiver import assemble_receiver
from audit_oshsky_remote_writers import decode,writes,SOURCE

TABLE={3580+i:v for i,v in enumerate((0xa550,0x0701,1,1,7,12,3540,4,4097,0))}
WORDS={3500,3503,3504,3505,3510,3511,3515,3642,3780,3839,*TABLE}

def validate(code):
    ins=decode(code)
    for x in ins:
        op,a=x['opcode'],x['args']
        if op==0xf31b and a!=[r(3580),r(3590)]:
            raise ValueError('Only the fixed FC03 worker is permitted')
        if op in (0xf4ac,0xf5ac) and a[1] in {r(n) for n in TABLE}:
            n=next(n for n in TABLE if r(n)==a[1])
            if op!=0xf5ac or a[0]!=TABLE[n]:
                raise ValueError('Read-only descriptor is immutable')
        if (op not in (0xf47f,0xf67f,0xf4ac,0xf5ac,0xf462,0xfd81,0xf31b,
                       0x6ffc,0x6ffd,0x6ffe,0x7fe8)
                and op>>12 not in (4,5,6,7,8,9,10,11,12)):
            raise ValueError('Unapproved probe instruction')
    for e in writes(ins):
        if e['opcode']==0xf31b:
            if (e['start'],e['count'],e['kind'])!=(r(3590),8,'word'):
                raise ValueError('Unapproved worker scratch range')
        else:
            allowed=({r(n) for n in WORDS} if e['kind']=='word' else
                     {0x390+2*n for n in (124,125)} if e['kind']=='timer' else
                     {0x810+n for n in range(1800,1807)})
            if e['count']!=1 or e['start'] not in allowed:
                raise ValueError('Forbidden probe destination')

def networks():
    rows=[]
    def emit(label,code):
        validate(code);rows.append((f'65.CRP{len(rows)+1:03d} | {label}',code))
    all_=w(0x4fe8);boot=bit('ORG',1924)
    for n in (3500,3503,3504,3515):emit(f'BOOT_R{n}',boot+mov(r(n),0))
    for n,value in TABLE.items():emit(f'FIXED_READ_TABLE_{n}',boot+mov(r(n),value))
    for n,value in ((3839,21575),(3642,0),(3780,0),(3505,1)):
        emit(f'CONTRACT_R{n}',all_+mov(r(n),value))
    emit('FINISHED_TO_IDLE',cmp('ORG','=',r(3500),30)+mov(r(3500),0))
    emit('MAXIMUM_DURATION',all_+timer(125,600))
    emit('STOP_AFTER_DURATION',contact('ORG',125,'T')+mov(r(3500),40))
    emit('DONE_CAPTURE',bit('ORG',1801)+bit('OR',1802)
         +cmp('AND','=',r(3500),20)+bit('OUT',1803))
    emit('VALID_REPLY',bit('ORG',1803)+bit('ANDN',1801)
         +cmp('AND','=',r(3590),0)+cmp('AND','=',r(3591),0x0103)+bit('OUT',1804))
    for n,src in ((3510,3590),(3511,3591)):
        emit(f'ACTUAL_WR_{n}',bit('ORG',1803)+mov(r(n),r(src),False))
    emit('CAPTURE_UNKNOWN',bit('ORG',1803)+mov(r(3515),0))
    emit('CAPTURE_VALID',bit('ORG',1804)+mov(r(3515),1))
    emit('COUNT_REAL_COMPLETION',bit('ORG',1803)+add(r(3503),r(3503),r(3505)))
    emit('FINISH',bit('ORG',1803)+mov(r(3500),30))
    emit('BETWEEN_READS',cmp('ORG','=',r(3500),0)+timer(124,10))
    emit('START_GATE',cmp('ORG','=',r(3500),0)+cmp('AND','<',r(3504),3)
         +contact('AND',124,'T')+bit('AND',1936)+bit('ANDN',1924)+bit('OUT',1805))
    emit('COUNT_READ',bit('ORG',1805)+add(r(3504),r(3504),r(3505)))
    emit('START_READ',bit('ORG',1805)+mov(r(3500),20))
    emit('READ_ABORT',cmp('ORG','<>',r(3500),20)+bit('AND',1800)+bit('OUT',1806))
    call=cmp('ORG','=',r(3500),20)+bit('AND',1936)+w(0x7fe8)+contact('LD',1806)
    call+=w(0xf31b,r(3580),r(3590))
    for flag,out in zip((0x6ffc,0x6ffd,0x6ffe),(1800,1801,1802)):
        call+=w(flag)+bit('OUT',out)
    emit('ONLY_FC03_PORT3_SLAVE1_PDU1000_SEVEN_WORDS',call)
    return rows

def build(raw):
    if hashlib.sha256(raw).hexdigest()!=SOURCE:
        raise ValueError('Expected the reviewed native r1j')
    return assemble_receiver(raw,networks(),validate)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path);p.add_argument('output',type=Path)
    a=p.parse_args()
    if 'TEST_ONLY' not in a.output.stem or a.output.suffix.lower()!='.pdw':
        p.error('A new TEST_ONLY .pdw is required')
    result=build(a.source.read_bytes())
    with a.output.open('xb') as f:f.write(result)

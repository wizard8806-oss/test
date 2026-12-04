"""Build the offline four-drive source-preserving reset service from pinned r1l."""
from pathlib import Path
import argparse

from build_oshsky_selective_reset import (
    BASE_SEQ, EXPECT, M_CLEAR, M_OWN, ORIGINAL, OWN_QUALITY, OWN_SEQ,
    PHASE, REASON, SNAP, TABLE, TARGET, add, assemble, bit, cmp, d, mov,
    network_inventory, r, w,
)
from compact_oshsky_reset_snapshots import compact_snapshots, compact_adjacent_copies

# Pending is the retained physical station address. Zero means no source debt.
PENDING, SAVED = d(3607), d(3608)
STEP, FAILED = r(3826), r(3827)
BUFFER = r(3818)
phase, reason = r(PHASE), r(REASON)
snap, target = r(SNAP), r(TARGET)


def eq(a, n, mode='ORG'):
    return cmp(mode, '=', a, n)


def outputs(*ops):
    if len(ops) == 1:
        return ops[0]
    return w(0xc400, 0x8fea) + ops[0] + b''.join(w(0x6400) + op for op in ops[1:])


def build(raw):
    compact, _, _ = compact_snapshots(raw)
    compact = compact_adjacent_copies(compact)
    part, rows, code, bounds = network_inventory(compact)
    before, edit = {}, {}
    def key(i):
        return f'65.CSR{i:03d}'
    def insert(i, label, gate, *ops):
        n = sum(map(len, before.values())) + 1
        before.setdefault(key(i), []).append((f'65.CFS{n:03d} | {label}', gate + outputs(*ops)))
    def guard(i, gate):
        k = key(i)
        pos = code[k].index(w(0xc400)) if w(0xc400) in code[k] else len(code[k])-2
        edit[k] = code[k][:pos] + gate + code[k][pos:]
    # Gate grants rather than normal RUN of any of the other three drives.
    # Pending recovery is allowed only for its original station.
    for i in range(4):
        k = next(k for k in code if k.startswith('65.CSR') and
                 code[k].endswith(cmp('AND','<>',d(3600),65535)+bit('OUT',1868)) and
                 eq(target, i+1,'AND') in code[k])
        insert(int(k[-3:]), 'SAME_RECOVERY_OWNER', eq(PENDING,0)+eq(PENDING,i+1,'OR'),bit('OUT',1868))
        edit[k] = code[k][:-2]+bit('AND',1868)+code[k][-2:]
    commit = eq(snap,1) + eq(phase,2,'AND')
    insert(81,'BEGIN',commit,mov(STEP,0),mov(FAILED,0))
    insert(81,'RESUME_RETURN_ONLY',commit+cmp('AND','=',PENDING,target,False),
           mov(STEP,6),mov(FAILED,1))
    guard(82,eq(PENDING,0,'AND'))
    # Once an operation can have changed the drive, recovery must not depend
    # on still seeing the initial fault. Quality, stopped status and no RUN
    # request remain mandatory for each transmission.
    insert(81,'RETURN_STAGE',eq(snap,2)+cmp('AND','>',STEP,5),bit('OUT',1833))
    for i in range(4):
        insert(81,'RETURN_PERMISSION',bit('ORG',1833)+eq(target,i+1,'AND')+bit('AND',1748+i)+
               bit('AND',M_CLEAR)+eq(r(OWN_QUALITY),1,'AND')+bit('AND',1871+i),
               bit('SET',M_OWN))
    # Select a single immutable FUN150 row before its one EN pulse. Settings
    # persist for the duration of ACT. No source transfer can write RUN.
    prep = eq(snap,2)+eq(phase,2,'AND')
    insert(103,'PREPARE_DEFAULT_WRITE',prep,mov(r(TABLE+3),3),mov(r(TABLE+8),3))
    for step in (0,3,7):
        insert(103,'READ_SOURCE',prep+eq(STEP,step,'AND'),mov(r(TABLE+3),1),mov(r(TABLE+8),61441))
    for step,value in ((1,6),(2,2),(4,6),(5,7),(6,None)):
        ops = [mov(BUFFER,SAVED,False) if value is None else mov(BUFFER,value)]
        if step in (2,6):
            ops.append(mov(r(TABLE+8),61441))
        insert(103,'PREPARE_PAYLOAD',prep+eq(STEP,step,'AND'),*ops)
    # The original selection rungs write slave<<8|6 each scan. A source read
    # must prove the same slave plus FC03, including the completion scan.
    insert(103,'THREE',w(0x4fe8),mov(r(3828),3))
    insert(103,'EXPECT_READ_FUNCTION',eq(r(TABLE+3),1),
           add(r(EXPECT),r(EXPECT),r(3828)).replace(w(0xf462),w(0xf464)))
    # Journal before an uncertain write, including a lost reply. A prior
    # STOP word cannot remove an outstanding obligation to restore source.
    insert(104,'JOURNAL_SWITCH',bit('ORG',1826)+eq(STEP,2,'AND'),mov(PENDING,target,False))
    # Successful transitions are evaluated on one immutable completed step.
    # Phase 10 gives the port and watchdog a full released scan between jobs.
    edit[key(115)] = bit('ORG',1868)+outputs(mov(phase,10),mov(reason,0))
    good = bit('ORG',1868)
    insert(116,'CAPTURE_STEP',good,mov(r(3829),STEP,False))
    was = lambda n: good+eq(r(3829),n,'AND')
    insert(116,'BAD_SOURCE_DEFAULT',was(0),mov(phase,6),mov(reason,7))
    for value in (0,1,2):
        insert(116,'SAVE_ACTUAL_SOURCE',was(0)+eq(BUFFER,value,'AND'),
               mov(SAVED,value),mov(STEP,4 if value==2 else 1),mov(phase,10),mov(reason,0))
    insert(116,'SOURCE_WRITE_ACK',was(2),mov(STEP,3))
    for step in (1,4):
        insert(116,'STOP_ACK',was(step),mov(STEP,step+1),mov(phase,12))
    insert(116,'STOP_SAMPLE_BARRIER',eq(snap,12),mov(r(BASE_SEQ),r(OWN_SEQ),False),mov(phase,11))
    insert(116,'STOP_CHECK',eq(snap,11)+cmp('AND','<>',r(BASE_SEQ),r(OWN_SEQ),False)+
           bit('AND',M_OWN),mov(phase,10))
    from build_drive_reset_r15 import bit as contact
    edit[key(79)] = code[key(79)][:8]+eq(snap,11,'OR')+code[key(79)][8:]
    insert(116,'STOP_CHECK_TIMEOUT',eq(snap,11)+contact('AND',126,'T'),mov(phase,6),mov(reason,10))
    insert(116,'VERIFY_CONTROL_SOURCE',was(3),mov(phase,6),mov(reason,7))
    insert(116,'SOURCE_IS_SERIAL',was(3)+eq(BUFFER,2,'AND'),mov(STEP,4),mov(phase,10),mov(reason,0))
    insert(116,'AFTER_RESET',was(5),mov(STEP,6))
    insert(116,'NO_SWITCH_TO_UNDO',was(5)+eq(SAVED,2,'AND'),mov(STEP,7))
    insert(116,'CHECK_RETURN',was(6),mov(STEP,7))
    insert(116,'RETURN_UNCONFIRMED',was(7),mov(phase,6),mov(reason,7))
    matched = was(7)+cmp('AND','=',BUFFER,SAVED,False)
    insert(116,'RETURN_MATCH',matched,bit('OUT',1833))
    insert(116,'RETURN_CONFIRMED',bit('ORG',1833),mov(PENDING,0))
    insert(116,'REQUIRE_NEW_SAMPLE',bit('ORG',1833),mov(phase,8),mov(reason,0))
    insert(116,'RELEASE_PORT',eq(snap,10),mov(phase,2))
    # Any error before restoration must still route to the original source.
    # A failed restoration remains retained for operator-initiated recovery.
    insert(118,'TRANSACTION_FAILED',eq(snap,2)+eq(snap,3,'OR')+eq(snap,11,'OR')+eq(phase,6,'AND'),bit('OUT',1833))
    insert(118,'RETURN_ON_FAILURE',bit('ORG',1833)+cmp('AND','>',PENDING,0)+cmp('AND','<',STEP,6),
           mov(STEP,6),mov(FAILED,1),mov(phase,10))
    insert(121,'UNCERTAIN_ATTEMPT',eq(phase,5)+eq(phase,9,'OR')+eq(FAILED,1,'AND'),mov(phase,6),mov(reason,7))
    edit[key(121)]=code[key(121)][:-2]+eq(PENDING,0,'AND')+code[key(121)][-2:]
    result, _, _, free = assemble(compact,part,rows,code,bounds,edit,before)
    return result, free//2


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    result, free=build(args.source.read_bytes())
    with args.output.open('xb') as f:
        f.write(result)
    print('Remaining program words',free)

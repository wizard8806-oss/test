"""Prepare a separate offline project from the verified Oshsky r3g native PLC."""
import hashlib
import struct
from pathlib import Path

from build_cascade_r10 import add, bit, cmp, d, mov, r, w
from build_drive_reset_r15 import bit as contact, timer
from build_oshsky_cascade_r3 import assemble, network_inventory, u16

R3G = "453f0af24646e44d71e21590afb23016bcac4a270a1ebdcef9b5913697f6dc72"
CAPTURE_STARTS = (68, 180, 291, 406)
CAPTURE_RELAY = 1894


def compact_captures(raw):
    """Reuse the same scan-local condition within each of four diagnostic snapshots."""
    if hashlib.sha256(raw).hexdigest() != R3G:
        raise ValueError("Expected the saved four-pump r3g project")
    part, rows, codes, bounds = network_inventory(raw)
    old_test = cmp("ORG", "=", r(3205), 1)
    updated_test = bit("ORG", CAPTURE_RELAY)
    guard = old_test + bit("OUT", CAPTURE_RELAY)
    start, end = 512, u16(part["image"], 270)
    for (word,) in struct.iter_unpack(">H", part["image"][start:end]):
        if word & 4095 == 0x810 + CAPTURE_RELAY and word >> 12 in (0,1,4,5,6,7,8,9,10,11,12):
            raise ValueError("The snapshot relay is already referenced")
    before, edited = {}, {}
    for first in CAPTURE_STARTS:
        group = [f"95.SD{n:04d}" for n in range(first, first + 107)]
        before[group[0]] = [(f"95.SR{first:04d} | SNAPSHOT_ENABLE", guard)]
        previous_end = bounds[group[0]][0]
        for key in group:
            body = codes[key]
            words = struct.unpack(f">{len(body)//2}H", body)
            # Only a conditional MOV, optionally qualified by a direct contact.
            if (bounds[key][0] != previous_end or not body.startswith(old_test)
                    or len(words) not in (7, 8) or words[-3] not in (0xf4ac, 0xf5ac)
                    or (len(words) == 8 and words[4] >> 12 not in (8, 9))
                    or words[-1] == r(3205)):
                raise ValueError("Unexpected diagnostic capture operation " + key)
            edited[key] = updated_test + body[len(old_test):]
            previous_end = bounds[key][1]
    final, added, delta, _ = assemble(raw, part, rows, codes, bounds, edited, before)
    return final, {"groups": len(added), "captures": len(edited), "recoveredWords": -delta // 2}


# R3780..3789 common readback; R3790/91 panel prepare/confirm; R3792/93 SCADA.
# R3794/95 are per-client replies. R3800..3809 is a one-row FUN150 descriptor.
# The nonconfigurable retentive D bank holds the ticket and four run inhibits.
# A ticket is never wrapped or reissued.
SIGNATURE = 27429
COUNTER, INHIBIT = 3600, 3601
PHASE, SOURCE, TARGET, TICKET, ORIGINAL, REASON, BASE_SEQ = range(3781, 3788)
TABLE, WR = 3800, 3810
SNAP, EXPECT, ISSUE_CODE, OWN_SEQ, OWN_CODE, OWN_QUALITY = range(3820, 3826)
M_IDLE, M_CLEAR, M_READY, M_EN, M_ABT, M_ACT, M_ERR, M_DN = range(1823, 1831)
M_SINGLE, M_OWN = (1831,1832)
BUS_ACT = (1021, 910, 931, 914, 918, 810, 814, 600, 670, 680, 690)
BASE_PORT_CALLS = ("65.S44","65.K46","65.K47C","65.K55","65.K61","65.F21",
                   "65.F25","65.00","65.38","65.42","65.48")
ALL = w(0x4fe8)


def program():
    networks = []

    def emit(label, body):
        networks.append((f"65.CSR{len(networks)+1:03d} | {label}", body))

    def put(dst, value):
        return mov(r(dst), value)

    def copy(dst, src):
        return mov(r(dst), r(src), False)

    def same(mode, reg, num):
        return cmp(mode, "=", r(reg), num)

    def different(mode, reg, num):
        return cmp(mode, "<>", r(reg), num)

    def actions(name, gate, *body):
        # Native ladder parallel outputs share a condition through TR0.
        for offset in range(0, len(body), 6):
            group = body[offset:offset+6]
            fan = group[0] if len(group) == 1 else (
                w(0xc400, 0x8fea) + group[0] + b"".join(w(0x6400)+v for v in group[1:]))
            emit(name+("_"+str(offset) if offset else ""), gate+fan)

    def fail(name, cond, reason):
        actions(name, cond, put(PHASE,6), put(REASON,reason))

    boot = bit("ORG",1924)
    actions("BOOT_VOLATILE",boot, *(put(n,0) for n in
            (PHASE,SOURCE,TARGET,TICKET,ORIGINAL,REASON,BASE_SEQ,3788,3789,*range(3790,3797))))
    actions("BOOT_TABLE",boot,*(put(TABLE+i,v) for i,v in enumerate(
        [0xa550,0x0701,0,3,1,12,3818,4,3,0])), put(3818,7))
    emit("MARKER",ALL+put(3780,SIGNATURE))
    emit("SYSTEM_PORT3_MODE",ALL+w(0xf6c6,d(4044),0xff08,r(3819)))
    emit("SINGLE_TRANSACTION_MODE",different("ORG",3819,0x5608)+bit("OUT",M_SINGLE))
    emit("SCAN_PHASE",ALL+copy(SNAP,PHASE))
    emit("IDLE_OR_TERMINAL",same("ORG",SNAP,0)+same("OR",SNAP,5)+same("OR",SNAP,6)+same("OR",SNAP,9)
         +bit("ANDN",1924)+bit("ANDN",M_ACT)+bit("OUT",M_IDLE))
    emit("CONTRACT",same("ORG",2554,32)+same("AND",2329,27110)+same("AND",3610,27428)
         +bit("OUT",1868))
    emit("FRESH_STATION",bit("ORG",1868)+same("AND",2893,1)
         +bit("AND",M_SINGLE)+bit("ANDN",1924)+bit("OUT",M_CLEAR))
    for i in range(4):
        # Underlying native snapshot reads U0-00 status, U0-01 fault and U0-03 Hz.
        # No station STOP or common READY contact is part of this permit.
        emit(f"P{i+1}_PUBLISH_INHIBIT",ALL+mov(r(3796+i),d(INHIBIT+i),False))
        emit(f"P{i+1}_FAULT_OR_RECONCILE",different("ORG",3612+i,0)
             +cmp("OR","=",d(INHIBIT+i),1)+bit("OUT",1868))
        emit(f"P{i+1}_FRESH_FAULT",bit("ORG",1748+i)+same("AND",3616+i,1)+bit("AND",1868)
             +cmp("AND","=",r(3612+i),r(2801+8*i),False)
             +bit("AND",M_CLEAR)+bit("OUT",1864+i))
        emit(f"P{i+1}_STOP_WITHOUT_RUN",same("ORG",2800+8*i,3)+same("AND",2803+8*i,0)+same("AND",2500+i,0)
             +bit("ANDN",i+1,"Y")+bit("ANDN",360+i)+bit("ANDN",380+i)
             +bit("ANDN",1200+i)+bit("ANDN",470+i)+bit("OUT",1871+i))
        emit(f"P{i+1}_FAULT_STOPPED",bit("ORG",1864+i)+bit("AND",1871+i)+bit("OUT",1815+i))

    # Idle prepare claims the shared transaction. A second writer sees BUSY.
    # A nonzero confirmation is never also interpreted as prepare.
    for j, addr in enumerate((3790,3792),1):
        request = different("ORG",addr,0)+bit("ANDN",1924)
        actions(f"CLIENT{j}_BUSY_DEFAULT",request,put(3793+j,1))
        gate = request+bit("AND",M_IDLE)
        actions(f"CLIENT{j}_CLAIM",gate,copy(TARGET,addr),put(SOURCE,j),put(3793+j,0),
                put(PHASE,7),put(REASON,2),put(ORIGINAL,0))
        emit(f"CLIENT{j}_CLOSE_GATE",same("ORG",PHASE,7)+bit("RST",M_IDLE))
    for i in range(4):
        grant = same("ORG",PHASE,7)+same("AND",TARGET,i+1)+bit("AND",1815+i)
        grant += cmp("AND","<>",d(COUNTER),65535)
        emit(f"P{i+1}_GRANT",grant+bit("OUT",1868))
        emit(f"P{i+1}_NEXT_TICKET",bit("ORG",1868)+add(d(COUNTER),d(COUNTER),r(2893)))
        actions(f"P{i+1}_OFFER",bit("ORG",1868),put(PHASE,1),put(REASON,0),copy(ORIGINAL,3612+i))
    # Only a successfully offered target can publish a new ticket. Keep it stable
    # for all subsequent phases, including an uncertain delivery or denied retry.
    emit("PUBLISH_OFFER",same("ORG",PHASE,1)+mov(r(TICKET),d(COUNTER),False))
    for i in range(4):
        denied = same("ORG",PHASE,7)+same("AND",TARGET,i+1)
        fail(f"P{i+1}_NO_FRESH_FAULT",denied+bit("ANDN",1864+i),12)
        fail(f"P{i+1}_RUN_OR_MOVEMENT",denied+bit("ANDN",1871+i),13)
    fail("DENIED_CONTEXT",same("ORG",PHASE,7),2)

    for i in range(4):
        sel = same("ORG",TARGET,i+1)
        actions(f"P{i+1}_OWN_READBACK",sel,copy(OWN_SEQ,3624+i),copy(OWN_CODE,3612+i),
                copy(OWN_QUALITY,3616+i),put(EXPECT,((i+1)<<8)|6))
    emit("DEFAULT_OWN_PERMIT",ALL+bit("RST",M_OWN))
    for i in range(4):
        emit(f"P{i+1}_CURRENT_PERMIT",same("ORG",TARGET,i+1)+bit("AND",1815+i)
             +cmp("AND","=",r(OWN_CODE),r(ORIGINAL),False)+bit("SET",M_OWN))
    for j,addr in enumerate((3791,3793),1):
        message = different("ORG",addr,0)+bit("ANDN",1924)
        actions(f"CLIENT{j}_REPLAY_DEFAULT",message,put(3793+j,3))
        emit(f"CLIENT{j}_TICKET_MATCH",(message+same("AND",SOURCE,j)
             +cmp("AND","=",r(addr),r(TICKET),False)+bit("OUT",1868)))
        commit = bit("ORG",1868)+same("AND",SNAP,1)+same("AND",PHASE,1)
        actions(f"CLIENT{j}_COMMIT",commit,put(PHASE,2),put(3793+j,0))
    actions("DRAIN_BOTH_MAILBOXES",ALL,*(put(n,0) for n in range(3790,3794)))
    emit("CONFIRM_WATCHDOG",same("ORG",SNAP,1)+timer(124,300))
    emit("BUS_WATCHDOG",same("ORG",SNAP,2)+same("OR",SNAP,3)+timer(125,70))
    emit("READBACK_WATCHDOG",same("ORG",SNAP,4)+timer(126,250))
    fail("CONFIRM_EXPIRED",contact("ORG",124,"T")+same("AND",SNAP,1),4)
    fail("CONTEXT_CHANGED",(same("ORG",SNAP,1)+same("OR",PHASE,2))+bit("ANDN",M_OWN),5)
    # An already-clear inhibited drive can only be reconciled by a fresh
    # operator confirmation. This path never reaches the FC06 dispatcher.
    actions("RECONCILE_WITHOUT_WRITE",same("ORG",PHASE,2)+same("AND",ORIGINAL,0),
            put(PHASE,8),put(REASON,14))
    # The previous phase and current phase both matter at scan boundaries.
    for i in range(4):
        emit(f"P{i+1}_LATCH_INHIBIT",same("ORG",PHASE,2)+same("AND",TARGET,i+1)+mov(d(INHIBIT+i),1))
        emit(f"P{i+1}_LOCAL_RUN_INHIBIT",cmp("ORG","=",d(INHIBIT+i),1)+bit("OUT",1819+i))
    # Remove only a stopped target's stale follower slot. D900..902 contains
    # the ordered followers, D903 their count. Leave their relative order intact.
    accepted = same("ORG",SNAP,1)+same("AND",PHASE,2)
    emit("CLEAN_SELECTED_FOLLOWER",accepted+bit("OUT",1868))
    for slot in range(3):
        eligible = (bit("ORG",1868)+cmp("AND",">",d(903),slot)
                    +cmp("AND","<",d(903),4)+cmp("AND","=",d(900+slot),r(TARGET),False))
        emit(f"OLD_SLOT_{slot+1}",eligible+bit("OUT",1883+slot))
    for slot in range(3):
        at_slot = bit("ORG",1883+slot)
        actions(f"REMOVE_OLD_SLOT_{slot+1}",at_slot,
                *(mov(d(900+k),d(901+k),False) for k in range(slot,2)),mov(d(902),0))
    found = bit("ORG",1883)+bit("OR",1884)+bit("OR",1885)
    emit("COUNT_REMAINING_FOLLOWERS",found+add(d(903),d(903),r(2893)).replace(w(0xf462),w(0xf464)))
    # A target already waiting for an add must never inherit that elapsed time.
    # No running member or another candidate's elapsed time is cleared.
    own_wait = bit("ORG",1868)+cmp("AND","=",d(904),r(TARGET),False)
    actions("DROP_SELECTED_OLD_WAIT",own_wait,mov(d(910),0),put(2896,0),put(2897,0))
    emit("PORT3_ACTIVE",bit("ORG",BUS_ACT[0])+b"".join(bit("OR",n) for n in BUS_ACT[1:])+bit("OUT",1868))
    emit("PORT_IDLE",bit("ORG",1936)+bit("ANDN",1868)
         +b"".join(bit("AND",n) for n in (827,947,1033))
         +b"".join(bit("ANDN",n) for n in (664,665,669,694))+bit("OUT",M_READY))
    fail("PORT_TIMEOUT",contact("ORG",125,"T")+same("AND",SNAP,2),6)
    emit("FIRE_ONCE",same("ORG",SNAP,2)+same("AND",PHASE,2)+bit("AND",M_OWN)
         +bit("AND",M_READY)+bit("OUT",M_EN))
    actions("DISPATCH",bit("ORG",M_EN),copy(TABLE+2,TARGET),put(PHASE,3),
            put(3788,65535),put(3789,0))
    # Do not drop the request if the drive clears its fault before the FC06 echo.
    # Wrong station context or unsafe movement still aborts a running job.
    emit("TARGET_UNSAFE_DEFAULT",ALL+bit("RST",1886))
    for i in range(4):
        emit(f"P{i+1}_LOST_STOP",same("ORG",TARGET,i+1)+bit("ANDN",1871+i)+bit("SET",1886))
    emit("ABORT_TRANSACTION",contact("ORG",125,"T")+bit("ORN",M_CLEAR)+bit("OR",1886)
         +different("OR",OWN_QUALITY,1)+bit("OUT",M_ABT))
    emit("FC06_ONE_REGISTER",bit("ORG",M_EN)+w(0x7fe8)+contact("LD",M_ABT)
         +w(0xf31b,r(TABLE),r(WR),0x6ffc)+bit("OUT",M_ACT)+w(0x6ffd)+bit("OUT",M_ERR)
         +w(0x6ffe)+bit("OUT",M_DN))
    done = same("ORG",SNAP,3)+bit("AND",M_DN)
    actions("STORE_NATIVE_REPLY",done,copy(3788,WR),copy(3789,WR+1))
    fail("UNKNOWN_DELIVERY",done,7)
    good = (done+bit("ANDN",M_ERR)+bit("ANDN",M_ABT)+same("AND",WR,0)
            +cmp("AND","=",r(WR+1),r(EXPECT),False))
    emit("ADDRESSED_ECHO",good+bit("OUT",1868))
    actions("ACCEPT_ADDRESSED_ECHO",bit("ORG",1868),put(PHASE,8),put(REASON,0))
    # One full scan barrier excludes a normal sample published later in the echo scan.
    actions("POST_ECHO_SEQUENCE",same("ORG",SNAP,8),put(PHASE,4),copy(BASE_SEQ,OWN_SEQ))
    fail("WRITE_TIMEOUT",contact("ORG",125,"T")+same("AND",SNAP,3),8)
    # Comparison is per drive and strictly after a verified FC06 completion.
    verify = same("ORG",SNAP,4)+same("AND",OWN_QUALITY,1)+bit("AND",M_CLEAR)+bit("ANDN",1886)
    verify += cmp("AND","<>",r(OWN_SEQ),r(BASE_SEQ),False)
    emit("OWN_NEW_SAMPLE",verify+bit("OUT",1868))
    actions("OWN_NEW_ZERO",bit("ORG",1868)+same("AND",OWN_CODE,0)+different("AND",ORIGINAL,0),
            put(PHASE,5),put(REASON,0))
    actions("RECONCILED_ZERO",bit("ORG",1868)+same("AND",OWN_CODE,0)+same("AND",ORIGINAL,0),
            put(PHASE,9),put(REASON,14))
    emit("MAY_REJOIN",same("ORG",PHASE,5)+same("OR",PHASE,9)+bit("OUT",1869))
    for i in range(4):
        # Release only admission to the existing scheduler. It alone sets
        # M1210+i and the output after the native stage-specific delay.
        emit(f"P{i+1}_RETURN_TO_QUEUE",bit("ORG",1869)+same("AND",TARGET,i+1)+mov(d(INHIBIT+i),0))
    fail("FAULT_REMAINS",bit("ORG",1868)+different("AND",OWN_CODE,0),9)
    fail("READBACK_TIMEOUT",contact("ORG",126,"T")+same("AND",PHASE,4),10)
    fail("READBACK_LOST",same("ORG",SNAP,4)+different("AND",OWN_QUALITY,1),11)
    fail("MOVED_DURING_READBACK",same("ORG",SNAP,4)+bit("AND",1886),13)
    return networks


def build(source):
    compact, savings = compact_captures(Path(source).read_bytes())
    part, rows, codes, bounds = network_inventory(compact)
    # Two uninterrupted slices of the existing first-sound recorder.
    # Its trigger, generation, mask and all output/payload operations stay intact.
    alarm_edits, alarm_before = {}, {}
    comparison = cmp("ORG","=",r(3562),1)
    for first,last in ((14,129),(130,159)):
        first_key = f"96.AR{first:03d}"
        alarm_before[first_key] = [(f"96.ARSR{first:03d} | SNAPSHOT_ENABLE",
                                    comparison+bit("OUT",CAPTURE_RELAY))]
        pc = bounds[first_key][0]
        for n in range(first,last+1):
            key = f"96.AR{n:03d}"
            v = codes[key]
            ws = struct.unpack(f">{len(v)//2}H",v)
            tail = ws[4:]
            while tail and tail[0] >> 12 in (8,9):
                tail = tail[1:]
            simple = len(tail)==3 and tail[0] in (0xf4ac,0xf5ac)
            counted = (len(tail)==8 and tail[:5]==(0xc400,0x8fe7,0x6400,0x9fe7,0xf462))
            first_bit = (len(tail)==7 and tail[0:2]==(0xf67f,0x21) and tail[3:5]==(0,0xf5ac))
            if (bounds[key][0] != pc or not v.startswith(comparison) or not (simple or counted or first_bit)
                    or r(3562) in ws[4:]):
                raise ValueError("Unexpected sound capture " + key)
            alarm_edits[key] = bit("ORG",CAPTURE_RELAY)+v[len(comparison):]
            pc = bounds[key][1]
    compact,_,reduction,_ = assemble(compact,part,rows,codes,bounds,alarm_edits,alarm_before)
    savings["soundSnapshotWords"] = -reduction//2
    part, rows, codes, bounds = network_inventory(compact)
    end = u16(part["image"],270)
    words = [x for x, in struct.iter_unpack(">H",part["image"][512:end])]
    allocation = {r(n) for n in range(3780,3826)} | {d(n) for n in range(COUNTER,INHIBIT+4)}
    if set(words) & allocation:
        raise ValueError("New data allocation overlaps an existing native operand")
    for i,word in enumerate(words[:-3]):
        if word == 0xf4ce:
            for start in words[i+1:i+3]:
                if any(start <= x <= start+2*words[i+3] for x in allocation):
                    raise ValueError("New data allocation intersects an existing block transfer")
    for n in (*range(1815,1834),*range(1864,1870),*range(1871,1887)):
        if any(word & 4095 == 0x810+n and word >> 12 in (0,1,4,5,6,7,8,9,10,11,12) for word in words):
            raise ValueError(f"M{n} already used")
    for n in (124,125,126):
        if 0x390+2*n in words or any(word & 4095 == 0x200+n and word >> 12 in (0,1,4,5,6,7,8,9,10,11,12) for word in words):
            raise ValueError(f"T{n} already used")
    keys = {k.split(" | ")[0]:k for k in codes}
    # Give every legacy job first opportunity in this scan. Do not mask its EN
    # pulse or ABT. FUN150 arbitrates the physical port itself (FBs ch.13).
    # Our single addressed packet can only start after all eleven existing
    # callers and only when the port and their activity/sequence flags are idle.
    original_calls=[(k,c) for k,c in codes.items() if w(0xf31b) in c]
    if tuple(k.split(" | ")[0] for k,c in original_calls)!=BASE_PORT_CALLS:
        raise ValueError("Port3 workers differ")
    for (k,c),active in zip(original_calls,BUS_ACT):
        if w(0x6ffc)+bit("OUT",active) not in c:
            raise ValueError("Port3 activity feedback differs "+k)
    next_key=next(k for k,span in bounds.items() if span[0]==bounds[original_calls[-1][0]][1])
    before={next_key:program()}
    edited={}
    # Only the addressed drive receives an extra series contact in its own
    # availability, manual permit, AUTO demand and final output. Existing
    # protection contacts and the other three drives' conditions are retained.
    key = next(k for k in codes if k.startswith("50.08 AUTO_PUMP1_AVAILABLE"))
    shared = codes[key]
    for i in range(4):
        can_add = keys[f"65.C{38+3*i:03d}"]
        remove = keys[f"65.C{101+i:03d}"]
        if not codes[can_add].endswith(bit("OUT",1228+i)) or not codes[remove].endswith(bit("RST",1210+i)):
            raise ValueError("Four-pump follower latch identities differ")
        edited[can_add] = codes[can_add][:-2]+bit("ANDN",1819+i)+codes[can_add][-2:]
        edited[remove] = codes[remove][:-2]+bit("OR",1819+i)+codes[remove][-2:]
        out = bit("OUT",408+i)
        if shared.count(out) != 1: raise ValueError("AUTO eligibility destination differs")
        shared = shared.replace(out,bit("ANDN",1819+i)+out)
        for prefix, coil in ((f"65.M{167+5*i}",bit("OUT",1630+i)),
                             (f"65.C{118+i}",bit("OUT",1200+i)),
                             (f"90.0{2+i}",bit("OUT",i+1,"Y"))):
            matches = [k for k,c in codes.items() if k.split(" | ")[0] == prefix and c.endswith(coil)]
            if len(matches) != 1: raise ValueError("Unexpected addressed RUN output "+prefix)
            k = matches[0]
            if prefix.startswith("65.C"):
                edited[k] = codes[k][:-2]+bit("ANDN",1819+i)+coil
            else:
                scratch = (1875 if prefix.startswith("65.M") else 1879)+i
                edited[k] = codes[k][:-2]+bit("OUT",scratch)
                next_key = next(name for name,span in bounds.items() if span[0]==bounds[k][1])
                before[next_key] = [(f"65.CSRG{scratch} | P{i+1}_INHIBIT_{prefix}",
                                      bit("ORG",scratch)+bit("ANDN",1819+i)+coil)]
    edited[key] = shared
    final, added, growth, free = assemble(compact,part,rows,codes,bounds,edited,before)
    return final, savings | {"serviceNetworks":len(added),"serviceWords":growth//2,"freeWords":free//2}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source",type=Path)
    ap.add_argument("output",type=Path)
    args = ap.parse_args()
    raw, stats = build(args.source)
    with args.output.open("xb") as output:
        output.write(raw)
    print(stats)

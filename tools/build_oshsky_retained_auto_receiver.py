"""Source-locked TEST_ONLY retained-AUTO receiver; no outputs or drive workers."""
import argparse
import hashlib
from pathlib import Path

from build_cascade_r10 import add, bit, cmp, d, mov, r, w
from build_drive_reset_r15 import bit as contact, timer
from build_oshsky_cascade_r3 import network_inventory
from build_oshsky_remote_control import program, ALL, LOCAL_AUTO_RELEASE, LOCAL_STOP_TIMER
from build_oshsky_reset_wire_receiver import assemble_receiver
from audit_oshsky_remote_writers import decode, writes, SOURCE

BENCH_ID = 21574
LOCAL = {
    "30.04": bit("ORGN",300)+bit("ANDN",301)+bit("OUT",305),
    "30.05": bit("ORG",300)+bit("AND",210)+bit("AND",102)+bit("AND",330)
               +cmp("AND","=",d(3606),0)+bit("OUT",320),
    "30.07": bytes.fromhex("493d88e28fe2895bc951"),
    "30.08": LOCAL_STOP_TIMER,
    "30.CMDL001": LOCAL_AUTO_RELEASE,
}
WRITABLE_R = {2329,2554,2840,2893,3770,3771,3772,3773,3780,3784,3839,*range(3640,3650)}
WRITABLE_M = {102,200,201,202,203,210,221,300,301,305,306,311,320,321,330,331,
              *range(360,364),*range(380,388),*range(1200,1204),*range(1210,1214),
              *range(1895,1912)}

def validate(code):
    ins = decode(code)
    if any(x["opcode"] not in (0xf47f,0xf67f,0xf4ac,0xf5ac,0xf462,0xfd81,0xc400,0x6400)
           and x["opcode"]>>12 not in (0,1,4,5,6,7,8,9,10,11,12) for x in ins):
        raise ValueError("Unapproved receiver instruction")
    for effect in writes(ins):
        allowed = ({r(n) for n in WRITABLE_R}|{d(3605),d(3606)} if effect["kind"]=="word"
                   else {0x390+2*n for n in (51,123,127)} if effect["kind"]=="timer"
                   else {0x810+n for n in WRITABLE_M})
        if effect["count"]!=1 or effect["start"] not in allowed:
            raise ValueError("Forbidden receiver destination")

def networks():
    nets=[]
    def emit(name,body):
        validate(body)
        nets.append((f"65.CRT{len(nets)+1:03d} | {name}",body))
    boot=bit("ORG",1924)
    for address,value in ((3772,1),(3773,0),(2840,0)):
        emit(f"BOOT_R{address}",boot+mov(r(address),value))
    for relay in (*range(360,364),*range(380,388)):
        emit(f"BOOT_CLEAR_M{relay}",boot+bit("RST",relay))
    for address,value in ((3839,BENCH_ID),(2554,32),(2329,27110),(2893,1),(3780,0),(3784,0)):
        emit(f"CONTRACT_R{address}",ALL+mov(r(address),value))
    emit("CLOCK",contact("ORGN",123,"T")+timer(123,10))
    emit("CLOCK_TICK",contact("ORG",123,"T")+add(r(2840),r(2840),r(2893)))
    for relay,op,address,value in ((300,"=",3772,1),(301,"=",3772,2),
            (306,">",3772,2),(102,"<>",3773,8),(330,"<>",3773,9),
            (311,"=",3773,7),(210,"<>",3773,5),(221,"<>",3773,6),
            *((200+i,"<>",3773,i+1) for i in range(4))):
        emit(f"TEST_INPUT_M{relay}",cmp("ORG",op,r(address),value)+bit("OUT",relay))
    emit("TEST_PERMIT",ALL+bit("OUT",331))
    for name,body in LOCAL.items(): emit(name,body)
    for label,body in program(compact_boot_mailboxes=True): emit(label,body)
    for address,source in ((3770,3605),(3771,3606)):
        emit(f"RETAINED_READBACK_{source}",ALL+mov(r(address),d(source),False))
    return nets

def build(raw):
    if hashlib.sha256(raw).hexdigest()!=SOURCE:
        raise ValueError("Expected the reviewed native r1j")
    _,_,codes,_=network_inventory(raw)
    codes={name.split(" | ")[0]:body for name,body in codes.items()}
    for name,body in LOCAL.items():
        if codes.get(name)!=body:
            raise ValueError("Saved local AUTO body differs: "+name)
    for label,body in program(compact_boot_mailboxes=True):
        if codes.get(label.split(" | ")[0])!=body:
            raise ValueError("Saved command body differs")
    return assemble_receiver(raw,networks(),validate)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path);p.add_argument("output",type=Path)
    args=p.parse_args()
    if "TEST_ONLY" not in args.output.stem or args.output.suffix.lower()!=".pdw":
        p.error("A new TEST_ONLY .pdw is required")
    result=build(args.source.read_bytes())
    with args.output.open("xb") as f: f.write(result)

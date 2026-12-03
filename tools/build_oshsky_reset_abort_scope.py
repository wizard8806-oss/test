"""Separate r1j candidate: shared-port Abort only belongs to reset phase3.

Phase3 includes an accepted/queued FC06 as well as an active transaction.
All existing abort causes remain effective there. No command EN, register,
operation, range or PLC/HMI/SCADA contract changes. Native/live proof required.
"""
import argparse
import hashlib
from pathlib import Path
from build_cascade_r10 import bit,cmp,r
from build_oshsky_cascade_r3 import network_inventory,assemble
from audit_oshsky_remote_writers import SOURCE

SCOPE=cmp("AND","=",r(3781),3)
KEY="65.CSR110"


def scope_abort(code):
    tail=bit("OUT",1827)
    if not code.endswith(tail) or code.count(tail)!=1 or SCOPE in code:
        raise ValueError("Expected the unchanged reset Abort output")
    return code[:-2]+SCOPE+tail


def build(raw):
    if hashlib.sha256(raw).hexdigest()!=SOURCE:
        raise ValueError("Expected reviewed saved native r1j")
    part,rows,codes,bounds=network_inventory(raw)
    out,_,delta,free=assemble(raw,part,rows,codes,bounds,{KEY:scope_abort(codes[KEY])},{})
    if delta!=8 or free!=8:raise ValueError("Unexpected native capacity/change")
    return out


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path);p.add_argument("output",type=Path)
    a=p.parse_args()
    if "TEST_ONLY" not in a.output.stem or a.output.suffix.lower()!=".pdw":
        p.error("Use a NEW TEST_ONLY .pdw until native/live acceptance")
    result=build(a.source.read_bytes())
    with a.output.open("xb") as f:f.write(result)

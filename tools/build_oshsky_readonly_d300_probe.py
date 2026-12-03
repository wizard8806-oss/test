"""TEST_ONLY fixed FC03, using the production D300..D307 scratch area.

No field writes and no explicit clearing of the retained worker words.
"""
import hashlib
from build_cascade_r10 import r,d,w
from audit_oshsky_remote_writers import decode,SOURCE
from build_oshsky_readonly_poll_probe import networks as base_networks,validate as base_validate
from build_oshsky_reset_wire_receiver import assemble_receiver


def remap(code,reverse=False):
    words=[]
    pairs={r(3590):d(300),r(3591):d(301)}
    if reverse:pairs={v:k for k,v in pairs.items()}
    for ins in decode(code):
        args=ins["args"][:]
        if ins["opcode"]==0xf4ac:args[0]=pairs.get(args[0],args[0])
        elif ins["opcode"] in (0xf47f,0xf67f):args[1]=pairs.get(args[1],args[1])
        elif ins["opcode"]==0xf31b:args[1]=pairs.get(args[1],args[1])
        words.extend([ins["opcode"],*args])
    return w(*words)


def validate(code):
    base_validate(remap(code,True))


def networks():
    rows=[(name,remap(code)) for name,code in base_networks()]
    for _,code in rows:validate(code)
    return rows


def build(raw):
    if hashlib.sha256(raw).hexdigest()!=SOURCE:raise ValueError("Expected reviewed native r1j")
    return assemble_receiver(raw,networks(),validate)

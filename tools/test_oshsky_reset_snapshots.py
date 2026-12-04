"""Compare native diagnostic windows word for word, including their boundary words."""
from copy import deepcopy
from itertools import product
from pathlib import Path
from random import Random
import sys

from build_oshsky_cascade_r3 import network_inventory
from validate_drive_reset_r15 import Machine


def exercise(original, candidate):
    def segment(raw):
        _, _, code, bounds = network_inventory(raw)
        start, end = bounds['95.SD0177'][0], bounds['95.SD0398'][0]
        return [code[k] for k in sorted(bounds,key=lambda k:bounds[k][0]) if start<=bounds[k][0]<end]
    old, new = segment(original), segment(candidate)
    rand=Random(421)
    for active,armed,bank,first,second in product((0,1), repeat=5):
        m=Machine()
        for bank_name in ('R','D'):
            for i in range(3840):m.regs[bank_name,i]=rand.randrange(65536)
        for i in range(1924):m.bits['M',i]=bool(rand.randrange(2))
        m.bits[m.contact(0xe6d)]=active
        m.bits[m.contact(0xe51)]=armed
        for addr,value in [(0x1cc4,4 if bank else 3),(0x2490,first),(0x2530,second)]:m.put(addr,value)
        other=deepcopy(m)
        for code in old:m.execute(code)
        for code in new:other.execute(code)
        for i in range(2400,2475):m.regs['D',i]=other.regs['D',i]
        assert m.regs==other.regs and m.bits==other.bits,(active,armed,bank,first,second)
    print('32 native diagnostic comparisons passed, including adjacent words')


if __name__=='__main__':exercise(*(Path(p).read_bytes() for p in sys.argv[1:]))

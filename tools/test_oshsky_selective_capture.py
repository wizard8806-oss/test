"""Prove the four r3g first-failure snapshots on the exact saved PLC image."""
import argparse
import random
from pathlib import Path
from struct import iter_unpack

from build_oshsky_cascade_r3 import network_inventory, u16
from build_oshsky_selective_reset import CAPTURE_STARTS, compact_captures
from validate_drive_reset_r15 import Machine


def validate(source):
    raw = source.read_bytes()
    candidate, stats = compact_captures(raw)
    base, _, old, _ = network_inventory(raw)
    part, _, new, _ = network_inventory(candidate)
    assert stats == {"groups": 4, "captures": 428, "recoveredWords": 1264}
    assert u16(part["image"], 264) == u16(base["image"], 264) + 1264
    rng = random.Random(20261128)
    trials = 0
    for start in CAPTURE_STARTS:
        group = [f"95.SD{i:04d}" for i in range(start, start + 107)]
        outputs = {int.from_bytes(old[k][-2:], "big") for k in group}
        for pending in (0, 1, 2, 65535):
            for _ in range(8):
                orig, test = Machine(), Machine()
                for name in group:
                    for (word,) in iter_unpack(">H", old[name]):
                        try:
                            key = orig.reg(word)
                        except ValueError:
                            continue
                        orig.regs[key] = rng.randrange(65536)
                    if len(old[name]) == 16:
                        contact = int.from_bytes(old[name][8:10], "big")
                        orig.bits[orig.contact(contact & 4095)] = bool(rng.getrandbits(1))
                orig.regs["R", 3205] = pending
                test.regs.update(orig.regs)
                test.bits.update(orig.bits)
                test.execute(new[f"95.SR{start:04d}"])
                for name in group:
                    orig.execute(old[name])
                    test.execute(new[name])
                assert orig.regs == test.regs, (start, pending, outputs)
                trials += 1
    return stats | {"equivalenceTrials": trials}


def sound_equivalence(source, candidate):
    """Exercise both recorder islands, including mask additions and first-bit capture."""
    _,_,old,_=network_inventory(source.read_bytes())
    _,_,new,_=network_inventory(candidate)
    rng=random.Random(3562)
    runs=0
    for first,last in ((14,129),(130,159)):
        group=[f"96.AR{i:03d}" for i in range(first,last+1)]
        for flag in (0,1,2,65535):
            for _ in range(8):
                before,after=Machine(),Machine()
                for name in group:
                    for word, in iter_unpack(">H",old[name]):
                        try:before.regs[before.reg(word)]=rng.randrange(65536)
                        except ValueError:pass
                        if word>>12 in (8,9):
                            before.bits[before.contact(word&4095)]=bool(rng.getrandbits(1))
                before.regs["R",3562]=flag
                after.regs.update(before.regs);after.bits.update(before.bits)
                after.execute(new[f"96.ARSR{first:03d}"])
                for name in group:
                    before.execute(old[name]);after.execute(new[name])
                assert before.regs==after.regs,(first,flag)
                runs+=1
    return runs


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source", type=Path)
    print(validate(ap.parse_args().source))

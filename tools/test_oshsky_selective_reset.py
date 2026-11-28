"""Run the candidate's serialized PLC networks against four independent local drives."""
import argparse
import re
from pathlib import Path

from build_oshsky_cascade_r3 import network_inventory
from build_oshsky_selective_reset import build, INHIBIT
from validate_drive_reset_r15 import Machine
from validate_oshsky_cascade_r3 import CascadeMachine


class LocalDrives(Machine):
    def mbus(self, sr, wr, en, abort):
        state = self.jobs.setdefault(sr, dict(active=False, done=False, error=False))
        if abort and state["active"]:
            state.update(active=False, done=True, error=True)
        if en and not self.edges.get(sr, False):
            table = [self.get(sr + 2*i) for i in range(10)]
            target = table[2]
            assert table == [0xa550, 0x0701, target, 3, 1, 12, 3818, 4, 3, 0]
            assert self.regs["R",3818] == 7 and 1 <= target <= 4
            assert self.bits["M",1936] and not self.bits["Y",target]
            assert not state["active"]
            self.transmissions.append((target, 6, 2, 7))
            state.update(active=True, error=False, done=False, remaining=self.latency,
                         wr=wr, slave=target, command=3, local=3818)
        self.edges[sr] = en
        return state


def exercise(raw):
    _, rows, ops, _ = network_inventory(raw)
    ordered = [label.split(" | ")[0] for _, label in rows if label.startswith("65.CSR") and label[6].isdigit()]
    assert ordered
    scenarios = []

    def scan(m, n=1):
        for _ in range(n):
            m.advance()
            for key in ordered:
                m.execute(ops[key])
            m.bits["M",1924] = False

    def bench(target, source=1):
        m = LocalDrives()
        for i in range(4):
            m.bits["M",1748+i] = True
            m.bits["Y",1+i] = i+1 != target
            m.regs["R",3616+i] = 1
            m.regs["R",3624+i] = 115+i
            m.regs["R",2800+8*i] = 3 if i+1 == target else 1
            m.regs["R",2500+i] = m.regs["R",2803+8*i] = 0 if i+1 == target else 350
            m.regs["R",3612+i] = m.regs["R",2801+8*i] = 9 if i+1 == target else 0
        m.regs.update({("R",2554):32, ("R",2329):27110, ("R",3610):27428, ("R",2893):1})
        for i in (1936, 827, 947, 1033):
            m.bits["M",i] = True
        m.bits["M",1924] = True
        scan(m, 2)
        return m, 3790+2*(source-1)

    def prepare(m, address, target):
        m.regs["R",address] = target
        scan(m)
        return m.regs["R",3784]

    def submit(m, address, target):
        token = prepare(m, address, target)
        assert token and m.regs["R",3781] == 1 and not m.transmissions
        m.regs["R",address+1] = token
        scan(m, 8)
        return token

    for n in range(1,5):
        for src in (1,2):
            m, addr = bench(n, src)
            token = submit(m, addr, n)
            assert m.transmissions == [(n,6,2,7)] and m.regs["R",3781] == 4
            # Zero with the old sequence and another drive's new sample prove nothing.
            m.regs["R",3611+n] = 0
            m.regs["R",3624 + n%4] += 1
            scan(m)
            assert m.regs["R",3781] == 4 and m.regs["R",3785] == 9
            m.regs["R",3623+n] += 1
            scan(m)
            assert m.regs["R",3781] == 5 and m.regs["R",3786] == 0
            assert m.regs["D",INHIBIT+n-1] == 0, "confirmed pump must return to the ordinary queue"
            assert sum(m.bits["Y",i] for i in range(1,5)) == 3
            m.regs["R",addr+1] = token
            scan(m, 3)
            assert len(m.transmissions) == 1
            scenarios.append(f"source{src}/drive{n}/fresh-zero")

    for change in ("quality", "running", "nonzero-frequency", "old-run", "new-start", "wrong-map", "no-fault"):
        m, addr = bench(4)
        if change == "quality": m.regs["R",3619] = 0
        if change == "running": m.regs["R",2824] = 1
        if change == "nonzero-frequency": m.regs["R",2827] = 2
        if change == "old-run": m.bits["M",363] = True
        if change == "new-start": m.bits["M",383] = True
        if change == "wrong-map": m.regs["R",2554] = 31
        if change == "no-fault": m.regs["R",3615] = 0
        token = prepare(m, addr, 4)
        m.regs["R",addr+1] = token
        scan(m, 6)
        assert not m.transmissions and m.regs["R",3786] != 0, change
        scenarios.append(change)

    for result in ("write", "write_tag", "timeout", "fault-remains", "lost-own-read"):
        m, addr = bench(4)
        m.failure = result
        submit(m, addr, 4)
        if result == "fault-remains": m.regs["R",3627] += 1
        if result == "lost-own-read": m.regs["R",3619] = 0
        scan(m, 340)
        assert len(m.transmissions) == 1 and m.regs["R",3781] == 6, result
        assert m.regs["R",3786] != 0 and m.regs["R",3785] == 9
        scenarios.append(result)

    m, addr = bench(4)
    m.regs["R",3792] = 1
    token = prepare(m, addr, 4)
    assert m.regs["R",3783] == 4 and m.regs["R",3795] != 0
    m.regs["R",3793] = token
    scan(m, 2)
    assert not m.transmissions
    m.regs["R",3791] = token
    scan(m, 8)
    assert m.transmissions == [(4,6,2,7)]
    scenarios.append("simultaneous/wrong-source")
    m, addr = bench(4)
    token = prepare(m, addr, 4)
    m.bits["M",1924] = True
    m.regs["R",addr+1] = token
    scan(m, 4)
    new_token = prepare(m, addr, 4)
    assert new_token != token
    m.regs["R",addr+1] = token
    scan(m, 6)
    assert not m.transmissions
    scenarios.append("restart/replay")
    for mask in range(16):
        for target in range(1,5):
            for locked in (False,True):
                m=LocalDrives()
                for i in range(4):
                    m.bits["M",1879+i]=bool(mask & (1<<i))
                    m.bits["M",1819+i]=locked and target==i+1
                    m.execute(ops[f"65.CSRG{1879+i}"])
                resulting=sum((1<<i) for i in range(4) if m.bits["Y",i+1])
                assert resulting==(mask & ~(1<<(target-1)) if locked else mask)
    scenarios.append("128 combinations of physical output masks and inhibits")
    m,addr=bench(4)
    token=prepare(m,addr,4)
    scan(m,305)
    m.regs["R",addr+1]=token;scan(m,4)
    assert not m.transmissions and m.regs["R",3786]==4
    scenarios.append("late-confirm-after-expiry")
    m,addr=bench(4)
    m.regs["D",4044]=0x5608
    token=prepare(m,addr,4)
    m.regs["R",addr+1]=token;scan(m,5)
    assert not m.transmissions
    scenarios.append("continuous-port-mode-denied")
    m,addr=bench(4)
    m.bits["M",600]=True
    token=prepare(m,addr,4);m.regs["R",addr+1]=token;scan(m,10)
    assert not m.transmissions
    m.bits["M",600]=False;scan(m,9);assert len(m.transmissions)==1
    scenarios.append("wait-for-active-normal-poll-owner")
    m,addr=bench(4)
    m.failure="write_tag"
    submit(m,addr,4)
    assert m.regs["R",3781]==6 and m.regs["D",INHIBIT+3]==1
    m.regs["R",3615]=m.regs["R",2825]=0
    m.regs["R",3627]+=1
    scan(m,3)
    assert m.regs["D",INHIBIT+3]==1
    token=prepare(m,addr,4)
    m.regs["R",addr+1]=token
    scan(m,4)
    assert m.regs["R",3781]==4 and len(m.transmissions)==1
    m.regs["R",3627]+=1
    scan(m,2)
    assert m.regs["R",3781]==9 and m.regs["R",3786]==14 and m.regs["D",INHIBIT+3]==0
    assert len(m.transmissions)==1
    scenarios.append("explicit-read-only-reconciliation-after-lost-echo")
    # Run the real r3g/r3h ladder for stage selection, countdown, stack and latch.
    # Before admission the stopped drive is still present in the follower stack
    # and the former add wait is one second from expiry.
    for target in range(1,5):
        others = [i for i in range(1,5) if i != target]
        for stage, preset in ((0,3),(1,5),(2,2)):
            m, addr = bench(target)
            stack = others[:stage]+[target]
            m.regs["D",903] = len(stack)
            for i,j in enumerate(stack): m.regs["D",900+i] = j
            m.regs["D",904] = target
            for kind,reg in (("D",910),("R",2896),("R",2897)):
                m.regs[kind,reg] = preset-1
            submit(m,addr,target)
            assert m.regs["D",903] == stage
            assert [m.regs["D",900+i] for i in range(stage)] == others[:stage]
            assert all(m.regs[k,reg]==0 for k,reg in (("D",910),("R",2896),("R",2897)))
            m.regs["R",3611+target]=0
            m.regs["R",3623+target]+=1
            scan(m,2)
            assert m.regs["R",3781]==5 and m.regs["D",INHIBIT+target-1]==0
            cas=CascadeMachine()
            cas.regs.update(m.regs);cas.bits.update(m.bits)
            cas.regs.update({("R",2120):30,("R",2121):480,("R",2122):220,
                    ("R",2123):3,("R",2124):4,("R",2125):10,("R",2884):5,
                    ("R",2885):2,("R",2886):27402,("R",2893):1,("R",2894):stage,
                    ("R",2895):0,("D",906):stage,("D",904):target,("D",909):0,
                    ("D",870):1,("D",871):490,("R",111):50})
            for n in (740,1140,969,854,1282):cas.bits["M",n]=True
            keys=[k for k in ops if re.match(r"^65\.C\d{3}",k) and 69<=int(k[4:7])<=117]
            def cascade(clock):
                cas.bits["M",1780]=clock
                for k in keys:cas.execute(ops[k])
            cascade(False)
            assert (cas.regs["R",3121],cas.regs["R",3122],cas.regs["R",3123])==(1,target,preset)
            for tick in range(preset+1):
                cascade(True)
                assert cas.bits["M",1260] == (tick==preset)
                cascade(False)
                if tick<preset:assert not cas.bits.get(("M",1209+target),False)
            assert cas.bits["M",1209+target] and cas.regs["D",903]==stage+1
            scenarios.append(f"full-native-delay/stage{stage+2}/physical{target}")
    return scenarios


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source", type=Path)
    args = ap.parse_args()
    raw, stats = build(args.source)
    print(stats, exercise(raw))

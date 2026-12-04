"""Exercise the saved native PLC reset networks using four independent local drives."""
from pathlib import Path
import sys
from build_oshsky_cascade_r3 import network_inventory
from validate_drive_reset_r15 import Machine


class Bus(Machine):
    def __init__(self, target, source, injection=None):
        super().__init__()
        self.target, self.source, self.injection = target, source, injection
        self.fault = 9
        self.serial_run = True
        self.dispatched = []
        self.scans = 0

    def mbus(self,sr,wr,en,abort):
        state=self.jobs.setdefault(sr,dict(active=False,error=False,done=False))
        if abort and state['active']:
            state.update(active=False,error=True,done=True)
        if en and not self.edges.get(sr,False):
            target,op,count,area,local,typ,remote = [self.get(sr+2*i) for i in range(2,9)]
            assert not state['active'] and target==self.target and not self.bits['Y',target]
            assert (count,area,local,typ)==(1,12,3818,4)
            val=self.regs['R',3818] if op==3 else None
            job=(op,remote,val)
            self.dispatched.append(job)
            state.update(active=True,error=False,done=False,wr=wr,job=job)
        self.edges[sr]=en
        return state

    def advance(self):
        self.scans+=1
        for state in self.jobs.values():
            if not state['active']:continue
            if self.injection==('timeout',len(self.dispatched)):continue
            op,remote,val=state['job']
            if remote==3:
                assert op==3 and val in (6,7)
                if val==6:self.serial_run=False
                else:
                    assert self.source==2 and not self.serial_run
                    if self.injection!='remains':self.fault=0
            elif remote==61441:
                if op==1:self.regs['R',3818]=self.source
                else:
                    assert op==3 and val in (0,1,2)
                    if val==2:assert not self.serial_run
                    self.source=val
            else:raise AssertionError(remote)
            bad=self.injection==len(self.dispatched)
            self.put(state['wr'],256 if bad else 0)
            reply_target=1+self.target%4 if self.injection==('wrong-slave',len(self.dispatched)) else self.target
            self.put(state['wr']+2,(reply_target<<8)+(3 if op==1 else 6))
            state.update(active=False,error=bad,done=True)
        i=self.target-1
        self.regs['R',3612+i]=self.regs['R',2801+8*i]=self.fault
        if self.scans%3==0 and self.injection!=('frozen',len(self.dispatched)):self.regs['R',3624+i]+=1


def exercise(raw):
    _, rows, ops, _=network_inventory(raw)
    keys=[s.split(' | ')[0] for _,s in rows if s.startswith(('65.CFS','65.CSR')) and
          (s.startswith('65.CFS') or s[6].isdigit())]
    def scan(m,n):
        for _ in range(n):
            m.advance()
            for k in keys:m.execute(ops[k])
            m.bits['M',1924]=False
    def bench(target,src,inj=None):
        m=Bus(target,src,inj)
        for i in range(4):
            m.bits['M',1748+i]=True
            m.bits['Y',i+1]=(i+1!=target)
            m.regs['R',3616+i]=1
            m.regs['R',3624+i]=32+i
            m.regs['R',2800+8*i]=3 if i+1==target else 1
            m.regs['R',2803+8*i]=m.regs['R',2500+i]=0 if i+1==target else 350
        m.regs.update({('R',2554):32,('R',2329):27110,('R',3610):27428,('R',2893):1})
        for b in (1936,827,947,1033,1924):m.bits['M',b]=True
        scan(m,2)
        return m
    def click(m,client):
        addr=3790+2*(client-1)
        m.regs['R',addr]=m.target
        scan(m,1)
        assert m.regs['R',3781]==1
        m.regs['R',addr+1]=m.regs['R',3784]
    for t in range(1,5):
        for src in (0,1,2):
            for client in (1,2):
                m=bench(t,src)
                click(m,client);scan(m,130)
                assert m.regs['R',3781]==5 and m.source==src and m.fault==0,(t,src,m.dispatched,m.regs['R',3781],m.regs['R',3786])
                assert m.dispatched.count((3,3,7))==1
                assert [j[2] for j in m.dispatched if j[:2]==(3,61441)]==([] if src==2 else [2,src])
                assert m.regs['D',3600+t]==0 and sum(m.bits['Y',i] for i in range(1,5))==3
    for bad in [1,2,3,4,5,6,7,8,'remains']:
        m=bench(1,1,bad);click(m,2);scan(m,160)
        assert m.regs['R',3781]==6 and m.regs['D',3601]==1,(bad,m.dispatched,m.regs['R',3781])
        assert m.dispatched.count((3,3,7))<=1 and m.source==1
        if bad in (7,8):
            assert m.regs['D',3607]==1
            before=len(m.dispatched)
            m.bits['M',1924]=True;scan(m,5)
            assert len(m.dispatched)==before
            click(m,1);scan(m,130)
            assert m.dispatched[before:]==[(3,61441,1),(1,61441,None)]
            assert m.regs['D',3607]==0
    for problem,at in [('timeout',3),('timeout',6),('wrong-slave',6),('wrong-slave',8),('frozen',2),('frozen',5)]:
        m=bench(1,1,(problem,at));click(m,1);scan(m,420)
        assert m.regs['R',3781]==6 and m.regs['D',3601]==1,(problem,at,m.dispatched,m.regs['R',3781])
        assert m.dispatched.count((3,3,7))<=1 and m.source==1
    print('6 timeout, wrong-slave and frozen-sequence paths passed')
    for until in range(3,9):
        m=bench(1,0);click(m,1)
        for _ in range(120):
            scan(m,1)
            if len(m.dispatched)==until:break
        assert len(m.dispatched)==until and m.regs['D',3607]==1
        # Cold CPU: only D journal remains. No outputs or serial jobs from
        # the interrupted transaction can be replayed by boot.
        fresh=bench(1,m.source)
        fresh.fault=m.fault
        for key,v in m.regs.items():
            if key[0]=='D':fresh.regs[key]=v
        fresh.bits['M',1924]=True
        scan(fresh,8)
        assert not fresh.dispatched
        click(fresh,2);scan(fresh,160)
        assert fresh.source==0 and fresh.dispatched==[(3,61441,0),(1,61441,None)]
        assert fresh.regs['D',3607]==0 and fresh.regs['D',3601]==1
    print('6 retained-journal cold-start points passed')
    print('24 addressed client/drive/source cases and 9 failure cases passed')


if __name__=='__main__':exercise(Path(sys.argv[1]).read_bytes())

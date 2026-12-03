"""An isolated model of a fixed read probe, with no drive-write capability."""
import unittest
from build_cascade_r10 import mov,r,w
from validate_drive_reset_r15 import Machine
from build_oshsky_readonly_poll_probe import networks,validate

class Reader(Machine):
    def mbus(self,sr,wr,en,abort):
        state=self.jobs.setdefault(sr,dict(active=False,error=False,done=False,remaining=0))
        if abort and state['active']:
            state.update(active=False,error=True,done=True)
        if en and not self.edges.get(sr,False):
            row=[self.get(sr+2*i) for i in range(10)]
            assert row==[0xa550,0x0701,1,1,7,12,3540,4,4097,0]
            self.transmissions.append(tuple(row))
            state.update(active=True,error=False,done=False,remaining=2,wr=wr)
        self.edges[sr]=en
        return state
    def advance(self):
        for job in self.jobs.values():
            if not job['active']:continue
            if self.failure=='never':continue
            job['remaining']-=1
            if job['remaining']>0:continue
            job.update(active=False,error=self.failure=='timeout',done=True)
            self.put(job['wr'],0x0a00 if self.failure=='timeout' else 0)
            self.put(job['wr']+2,0x0103)
            if self.failure!='timeout':
                for i,n in enumerate((3,9,500,0,0,0,0)):self.regs['R',3540+i]=n

class ProbeTests(unittest.TestCase):
    def run_probe(self,failure=None):
        cpu=Reader();cpu.failure=failure;cpu.bits['M',1936]=True
        for tick in range(200):
            cpu.bits['M',1924]=tick==0
            for _,code in networks():cpu.execute(code)
            cpu.advance()
        self.assertEqual(len(cpu.transmissions),3)
        self.assertEqual(cpu.regs['R',3503],3)
        self.assertFalse(any(k[0] in ('D','Y') for k in cpu.regs))
        self.assertFalse(any(k[0]=='Y' for k in cpu.bits))
        return cpu
    def test_three_real_reply_slots_then_stop(self):
        cpu=self.run_probe()
        self.assertEqual(cpu.regs['R',3515],1)
        self.assertEqual(cpu.regs['R',3541],9)
    def test_timeout_never_becomes_valid_zero(self):
        cpu=self.run_probe('timeout')
        self.assertEqual(cpu.regs['R',3515],0)
        self.assertEqual(cpu.regs['R',3510],0x0a00)
    def test_extra_outputs_and_write_descriptor_are_rejected(self):
        for code in (w(0x4fe8,0xc101),w(0x4fe8)+mov(r(3583),3),
                     w(0x4fe8)+mov(r(2100),400)):
            with self.assertRaises(ValueError):validate(code)
    def test_same_native_d300_scratch_is_read_only(self):
        from build_oshsky_readonly_d300_probe import networks as dnet,validate as dv
        from build_cascade_r10 import d
        rows=dnet()
        cpu=Reader();cpu.failure=None;cpu.bits['M',1936]=True
        for tick in range(200):
            cpu.bits['M',1924]=tick==0
            for _,code in rows:cpu.execute(code)
            cpu.advance()
        self.assertEqual(len(cpu.transmissions),3)
        self.assertEqual(cpu.regs['D',300],0)
        self.assertEqual(cpu.regs['D',301],0x0103)
        self.assertEqual(cpu.regs['R',3515],1)
        for _,code in rows:dv(code)
        with self.assertRaises(ValueError):dv(w(0x4fe8)+mov(d(300),7))
    def test_d300_direct_writes_are_rejected(self):
        from build_oshsky_readonly_d300_probe import networks as dnet,validate as dv
        from build_cascade_r10 import d,bit
        for _,code in dnet():dv(code)
        for code in (w(0x4fe8)+mov(d(300),0),
                     bit('ORG',1924)+mov(d(300),7),
                     bit('ORG',1924)+mov(d(308),0)):
            with self.assertRaises(ValueError):dv(code)
    def test_total_timeout_stops_a_worker_without_a_reply(self):
        cpu=Reader();cpu.failure='never';cpu.bits['M',1936]=True
        for tick in range(800):
            cpu.bits['M',1924]=tick==0
            for _,code in networks():cpu.execute(code)
            cpu.advance()
        self.assertEqual(len(cpu.transmissions),1)
        self.assertEqual(cpu.regs['R',3500],40)
        self.assertEqual(cpu.regs['R',3515],0)
        self.assertFalse(any(s['active'] for s in cpu.jobs.values()))

if __name__=='__main__':unittest.main()

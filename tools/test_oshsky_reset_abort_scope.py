import itertools,unittest
from build_cascade_r10 import bit,cmp,r
from build_drive_reset_r15 import bit as contact
from validate_drive_reset_r15 import Machine
from build_oshsky_reset_abort_scope import scope_abort

CAUSE=contact('ORG',125,'T')+bit('ORN',1824)+bit('OR',1886)+cmp('OR','<>',r(3825),1)+bit('OUT',1827)

class ResetAbortScopeTests(unittest.TestCase):
    def test_idle_does_not_abort_shared_port_and_active_causes_are_preserved(self):
        scoped=scope_abort(CAUSE)
        for phase in range(9):
            for timeout,clear,unsafe,quality in itertools.product((0,1),repeat=4):
                cpu=Machine()
                cpu.bits['T',125]=bool(timeout);cpu.bits['M',1824]=bool(clear)
                cpu.bits['M',1886]=bool(unsafe);cpu.regs['R',3825]=quality
                cpu.regs['R',3781]=phase
                cpu.execute(scoped)
                expected=phase==3 and bool(timeout or not clear or unsafe or quality!=1)
                self.assertEqual(cpu.bits['M',1827],expected,(phase,timeout,clear,unsafe,quality))
    def test_queued_transaction_can_be_aborted_before_act(self):
        cpu=Machine();cpu.regs['R',3781]=3;cpu.bits['M',1828]=False
        cpu.regs['R',3825]=0
        cpu.execute(scope_abort(CAUSE))
        self.assertTrue(cpu.bits['M',1827])
    def test_only_tail_scope_is_added(self):
        self.assertEqual(scope_abort(CAUSE),CAUSE[:-2]+cmp('AND','=',r(3781),3)+CAUSE[-2:])
        for bad in (CAUSE+bit('OUT',1827),CAUSE[:-2]+bit('OUT',1828)):
            with self.assertRaises(ValueError):scope_abort(bad)

if __name__=='__main__':unittest.main()

"""Offline tests of the non-actuating native retained-AUTO receiver."""
import unittest
from build_cascade_r10 import d, mov, w
from validate_drive_reset_r15 import Machine
from build_oshsky_retained_auto_receiver import networks, validate

class NoDrive(Machine):
    def mbus(self,*args):
        raise AssertionError("No drive communication is allowed")

class RetainedAutoTests(unittest.TestCase):
    def scan(self,cpu,boot=False,count=1):
        for _ in range(count):
            cpu.bits["M",1924]=boot
            for _,body in networks():
                cpu.execute(body)
            self.assertFalse(cpu.transmissions)
            self.assertFalse(any(k=="Y" and v for (k,n),v in cpu.bits.items()))
            self.assertTrue(all(n in (3605,3606) for k,n in cpu.regs if k=="D"))

    def test_boot_in_auto_keeps_retained_stop_and_counter(self):
        c=NoDrive();c.regs["D",3605]=123;c.regs["D",3606]=1
        c.regs["R",3640]=2;c.regs["R",3641]=123
        c.bits["T",51]=True
        self.scan(c,True)
        self.scan(c,count=15)
        self.assertEqual(c.regs["D",3605],123)
        self.assertEqual(c.regs["D",3606],1)
        self.assertFalse(c.bits["M",320])
        self.assertEqual(c.regs["R",3640],0)

    def test_native_confirmed_stop_then_local_stop_auto(self):
        c=NoDrive();self.scan(c,True)
        c.regs["R",3640]=2;self.scan(c)
        ticket=c.regs["R",3645]
        self.assertGreater(ticket,0)
        c.regs["R",3641]=ticket;self.scan(c,count=2)
        self.assertEqual(c.regs["D",3606],1)
        self.assertFalse(c.bits["M",320])
        self.scan(c,True)
        self.assertEqual(c.regs["D",3606],1)
        c.regs["R",3772]=0;self.scan(c,count=12)
        self.assertEqual(c.regs["D",3606],0)
        c.regs["R",3772]=1;self.scan(c,count=2)
        self.assertTrue(c.bits["M",320])
        self.assertEqual(c.regs["D",3605],ticket)

    def test_manual_invalid_and_protection_do_not_release_hold(self):
        for mode,guard in ((2,0),(3,0),(0,5)):
            c=NoDrive();c.regs["D",3606]=1;self.scan(c,True)
            c.regs["R",3772]=mode;c.regs["R",3773]=guard
            self.scan(c,count=20)
            self.assertEqual(c.regs["D",3606],1)

    def test_no_extra_retained_or_hardware_writes(self):
        with self.assertRaises(ValueError):
            validate(w(0x4fe8)+mov(d(3607),1))
        with self.assertRaises(ValueError):
            validate(w(0x4fe8,0xc101))
        with self.assertRaises(ValueError):
            validate(w(0x4fe8,0xf31b,0x2000,0x2100))

if __name__=="__main__":
    unittest.main()

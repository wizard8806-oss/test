"""Execute real ladder bytecode in local memory; no serial or PLC writes."""
import unittest
from build_oshsky_native_fault_inhibit import fault_record, latch_fault
from validate_drive_reset_r15 import Machine


def sample(pump, code=9, previous=0, fresh=True, boot=False, held=0):
    i = pump - 1
    m = Machine()
    m.bits["M", 1744 + i] = fresh
    m.bits["M", 1924] = boot
    m.regs["R", 2801 + 8 * i] = code
    m.regs["R", 3612 + i] = previous
    m.regs["D", 3601 + i] = held
    m.execute(latch_fault(fault_record(pump), pump))
    return m


class NativeFaultInhibitTests(unittest.TestCase):
    def test_fresh_fault_latches_only_its_physical_pump(self):
        for pump in range(1, 5):
            m = sample(pump)
            self.assertEqual(m.regs["D", 3600 + pump], 1)
            self.assertEqual(m.regs["R", 3628], 1)
            self.assertFalse(m.transmissions)
            self.assertTrue(all(m.regs.get(("D", 3600 + other), 0) == 0
                                for other in range(1, 5) if other != pump))

    def test_unchanged_fault_still_latches_without_new_sound_event(self):
        m = sample(1, previous=9)
        self.assertEqual(m.regs["D", 3601], 1)
        self.assertEqual(m.regs.get(("R", 3628), 0), 0)

    def test_unknown_and_boot_do_not_treat_retained_code_as_fresh(self):
        for kwargs in [dict(fresh=False), dict(boot=True)]:
            m = sample(1, **kwargs)
            self.assertEqual(m.regs["D", 3601], 0)

    def test_received_zero_does_not_clear_operator_reset_inhibit(self):
        for held in (0, 1):
            m = sample(1, code=0, previous=9, held=held)
            self.assertEqual(m.regs["D", 3601], held)
            self.assertEqual(m.regs.get(("R", 3628), 0), 0)


if __name__ == "__main__":
    unittest.main()

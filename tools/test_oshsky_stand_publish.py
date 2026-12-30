"""Execute the same stand-only instructions with edge cases and fault injection."""
from datetime import timedelta
import unittest

from check_oshsky_stand_block import START, StandCPU
from oshsky_gateway_lab.stand_block import SOURCES, admit, decode, wire
from oshsky_gateway_lab.stand_rtc import Format
from oshsky_gateway_lab.station_rtc import Trust, millis
from oshsky_gateway_lab.zero_stream import Rejected
from prepare_oshsky_stand_block import BANK, COUNT, STAGE, plan


PROGRAM = tuple(code for label, code in plan())
CLOCK = Trust(1, 180, millis(START, 180), 0, 250, 0, 180000)


def parse(row):
    return decode(wire(row), convention=Format("binary", 7))


class Publish(unittest.TestCase):
    def setUp(self):
        self.cpu = StandCPU()
        self.cpu.bits["M", 1954] = True
        self.cpu.regs.update({("R", i): i for i in SOURCES})
        self.cpu.regs.update({("R", 2329): 27110, ("R", 2554): 32})

    def scan(self, second, *, first=False, high=True, stamp=None):
        cpu = self.cpu
        cpu.bits["M", 1924] = first
        cpu.bits["M", 1922] = high
        cpu.regs["R", 2840] = second & 65535
        return cpu.run(PROGRAM, stamp or START + timedelta(seconds=second))

    def test_publish_boundaries_and_sources(self):
        a = self.scan(0, first=True)
        self.assertEqual(a[:6], (1, 0, 1, 0, 0, 4))
        self.assertEqual(a[13:77], tuple(self.cpu.regs["R", i] for i in SOURCES))
        self.assertEqual(a[77:], a[:3])
        self.cpu.regs["R", 2302] = 213
        for level in (True, True, False, False):
            self.assertEqual(self.scan(0, high=level), a)
        b = self.scan(1)
        self.assertEqual(parse(b).revision, 2)
        self.assertEqual(parse(b).registers[2302], 213)
        self.assertEqual(self.cpu.seen, self.cpu.allowed - {STAGE+1, STAGE+3, STAGE+4})

    def test_both_analog_channels_and_stuck_done(self):
        self.scan(0, first=True)
        cpu = self.cpu
        for ch in (1, 2):
            cpu.bits["M", 602] = True
            for row, tag, error in ((ch-1, 256*ch+3, False), (ch+3, 256*ch+6, False),
                                    (ch+3, 256*(3-ch)+3, False), (ch+3, 256*ch+3, True)):
                cpu.regs["D", 300], cpu.regs["D", 301] = row, tag
                cpu.bits["M", 601] = error
                self.scan(0, high=False)
                self.assertEqual(cpu.regs.get(("R", STAGE+2+ch), 0), 0)
            cpu.bits["M", 601] = False
            for _ in range(100):
                self.scan(0, high=False)
            self.assertEqual(cpu.regs["R", STAGE+2+ch], 1)
        self.assertEqual(parse(self.scan(1)).pressure_counts, (1, 1))

    def test_full_carry_wrap_and_boot(self):
        cpu = self.cpu
        cpu.regs["R", STAGE] = 65534
        cpu.regs["R", STAGE+1] = 65535
        a = parse(self.scan(0, first=True))
        self.scan(0, high=False)
        b = parse(self.scan(1))
        self.assertEqual((a.revision, b.revision), (0xffffffff, 0))
        self.assertEqual(admit(b, a, trust=CLOCK, now=1500).age_ms[1], 750)
        self.scan(1, high=False)
        reboot = parse(self.scan(2, first=True))
        self.assertEqual(reboot.epoch, 2)
        with self.assertRaises(Rejected):
            admit(reboot, b, trust=CLOCK, now=2100)

    def test_clock_error_between_ticks_retires_epoch(self):
        for flag in range(1952, 1956):
            self.setUp()
            self.scan(0, first=True)
            self.scan(0, high=False)
            a = parse(self.scan(1))
            self.cpu.bits["M", flag] = flag != 1954
            for _ in range(3):
                self.scan(1, high=False)
            self.cpu.bits["M", flag] = flag == 1954
            b = parse(self.scan(2))
            self.assertEqual(b.epoch, 2)
            with self.assertRaises(Rejected):
                admit(b, a, trust=CLOCK, now=2100)
            self.scan(2, high=False)
            self.cpu.bits["M", flag] = flag != 1954
            with self.assertRaises(Rejected):
                parse(self.scan(3))

    def test_stopped_rtc_and_counter_no_refresh(self):
        a = parse(self.scan(0, first=True))
        self.scan(0, high=False)
        stopped = parse(self.scan(1, stamp=START))
        with self.assertRaises(Rejected):
            admit(stopped, a, trust=CLOCK, now=1600)
        self.assertEqual(parse(self.scan(2)), stopped)
        self.assertEqual(self.cpu.bank(), stopped.words)

    def test_all_positions_including_repeated_prefixes(self):
        # A reader of a consistent old prefix then a consistent new suffix.
        a = self.scan(0, first=True)
        self.scan(0, high=False)
        b = self.scan(1)
        self.assertEqual((BANK, COUNT), (3000, 80))
        for split in range(COUNT+1):
            row = a[:split] + b[split:]
            if row not in (a, b):
                with self.assertRaises(Rejected):
                    parse(row)
            else:
                self.assertEqual(parse(row).words, row)


if __name__ == "__main__":
    unittest.main()

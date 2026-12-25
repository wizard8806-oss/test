"""Check the saved port setup in two private PDWs. No serial/network I/O.

Only setup and the two heartbeat copies are executed. First-scan, Y states
and the clock word are inputs. This cannot time a reply or detect a reboot.
"""
import argparse
from itertools import product
from pathlib import Path
import unittest

from audit_oshsky_r1m import (
    PDW, SKM, checked, dependencies, hmi_references, indexed, opc_words, word_name,
)
from audit_oshsky_remote_writers import bus_audit, decode
from build_cascade_r10 import bit, mov, r, w
from prepare_oshsky_r1q import CANDIDATE, check_bus
from validate_three_pump_pdw_candidate import Machine

SETUP = "95.W032 | WORD_STATUS_VERSION#1"
CONFIG = {4043: 0x5641, 4045: 0x0014, 4044: 0x5641, 4047: 0x5510}
# Include both ports' timeouts, FUN150 options (D, not R) and port status.
WATCH = {"R4043", "R4044", "R4045", "R4047", "R4048", "D4043", "D4044",
         "M1924", "M1936", "M1937", "M1938", "M1939"}


class SetupCPU(Machine):
    def reg(self, operand):
        if operand in (0x296, 0x298, 0x29a, 0x29e):
            return "R", int(word_name(operand)[1:])
        return super().reg(operand)

    def scan_setup(self, code, mask, first):
        self.bits["M", 1924] = first
        for i in range(4):
            self.bits["Y", i+1] = bool(mask & (1 << i))
        # Distinct test values expose even a redundant reload in a later scan.
        initial = {("R", n): 0xA000 + n for n in (*CONFIG, 4048)}
        self.regs = initial.copy()
        self.execute(code)
        expected = {**initial, ("R", 2554): 32}
        if first:
            expected.update({("R", n): v for n, v in CONFIG.items()})
        if self.regs != expected:
            raise ValueError(f"Unexpected setup effect: first={first}, Y mask={mask}")


def check_setup(code):
    # Confirm each enable directly as well as testing its memory effects.
    ops = decode(code)
    if (len(ops) != 10 or [i["opcode"] for i in ops] !=
            [0x4fe8, 0xf5ac] + [0x4f94, 0xf5ac] * 4):
        raise ValueError("Unexpected first-scan guard or setup instruction")
    for mask in range(16):
        SetupCPU().scan_setup(code, mask, True)
    for previous, current in product(range(16), repeat=2):
        cpu = SetupCPU()
        cpu.scan_setup(code, previous, False)
        cpu.scan_setup(code, current, False)


def check_inventory(readers, writers, external):
    actual = {k: v for k, v in writers.items() if k in WATCH}
    if actual != {f"R{n}": {SETUP} for n in CONFIG}:
        raise ValueError("Unexpected port writer")
    if WATCH.intersection(external):
        raise ValueError("Port reference in panel or reference OPC map")
    if ({"M1938", "M1939"} & readers.keys() or "M1936" not in readers
            or SETUP not in readers["M1924"]):
        raise ValueError("Unexpected first-scan or port-status dependency")


def check_clocks(codes, writers, opc):
    # Count pulses of M1922. Copies are not independent sources of time.
    source = "95.A100 | PLC_ALIVE_COUNTER#1"
    if (writers["R2840"] != {source} or codes[source] !=
            bit("ORG", 1922) + w(0xf096, r(2840), 0x5feb)):
        raise ValueError("Unexpected PLC clock")
    for target, name, tag in ((2508, "65.I002 | CURRENT_HEARTBEAT#1", "CurrentExportHeartbeat"),
                              (3648, "65.CMD011", "RemoteAliveCounter")):
        key = f"R{target}"
        if (writers[key] != {name} or not opc[key].endswith("." + tag)
                or codes[name] != w(0x4fe8) + mov(r(target), r(2840), immediate=False)):
            raise ValueError("Unexpected clock binding")
        cpu = Machine()
        for value in (21299, 21548, 65535, 0, 1):
            cpu.regs["R", 2840] = value
            cpu.execute(codes[name])
            if cpu.regs.get(("R", target)) != value:
                raise ValueError("Clock copy failed")


def verify(old, new, panel):
    opc = opc_words()
    refs = hmi_references(checked(panel, SKM))[0] | opc.keys()
    results = []
    for path, fingerprint in ((old, PDW), (new, CANDIDATE)):
        part, codes = indexed(checked(path, fingerprint))
        bus = bus_audit(codes, part["records"], include_sources=True)
        readers, writers = dependencies(codes, bus)
        check_inventory(readers, writers, refs)
        check_clocks(codes, writers, opc)
        check_setup(codes[SETUP])
        workers = {key: body for key, body in codes.items()
                   if any(i["opcode"] == 0xf31b for i in decode(body))}
        if len(workers) != 12:
            raise ValueError("Unexpected number of FUN150 networks")
        results.append((bus, codes[SETUP], workers))
    check_bus(results[0][0], results[1][0])
    if results[0][1:] != results[1][1:]:
        raise ValueError("Setup or communication worker code changed")
    print("PASS r1m and r1q: 16 initial masks, 256 normal Y transitions each")
    print("PASS identical setup, 12 FUN150 networks, reviewed buffers and bindings")
    print("PASS R2840 copied to R2508 and R3648, including 65535 -> 0")


class GuardTests(unittest.TestCase):
    # Small fixtures exercise the checks without needing the private files.
    rung = (w(0x4fe8, 0xf5ac, 32, 0x1df4) +
            b"".join(bit("ORG", 1924) + w(0xf5ac, CONFIG[n], 0x296+2*(n-4043))
                     for n in CONFIG))
    readers = {"M1924": {SETUP}, "M1936": {"poll"}}
    writers = {f"R{n}": {SETUP} for n in CONFIG}

    def test_setup(self):
        check_setup(self.rung)
        check_inventory(self.readers, self.writers, set())

    def test_y2_reload(self):
        changed = self.rung.replace(w(0x4f94), w(0x4102))
        with self.assertRaisesRegex(ValueError, "guard"):
            check_setup(changed)
        with self.assertRaisesRegex(ValueError, "setup effect"):
            SetupCPU().scan_setup(changed, 2, False)

    def test_wrong_slave_port(self):
        with self.assertRaisesRegex(ValueError, "setup effect"):
            check_setup(self.rung.replace(w(0x5510), w(0x5508)))

    def test_other_writer_or_binding(self):
        with self.assertRaisesRegex(ValueError, "writer"):
            check_inventory(self.readers, {**self.writers, "R4048": {"other"}}, set())
        with self.assertRaisesRegex(ValueError, "reference"):
            check_inventory(self.readers, self.writers, {"R4044"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("r1m", "r1q", "r1l"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    verify(args.r1m, args.r1q, args.r1l)

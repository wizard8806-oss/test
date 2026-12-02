"""Exercise serialized command and original manual-control bytecode offline."""
import argparse
from pathlib import Path

from build_oshsky_cascade_r3 import network_inventory
from build_oshsky_remote_control import (
    PREPARE, CONFIRM, MARKER, PHASE, COMMAND, TICKET, REASON, SOURCE_ID,
    COUNTER, AUTO_HOLD, VERSION, ALIVE,
)
from validate_drive_reset_r15 import Machine


class LocalStation(Machine):
    def mbus(self, *args):
        raise AssertionError("Command test attempted drive communication")


def check(path):
    _, _, codes, _ = network_inventory(Path(path).read_bytes())
    service = [(name, body) for name, body in codes.items() if name.startswith("65.CMD")]
    assert service
    guards = [(name, body) for name, body in codes.items() if name.startswith(("30.05", "30.07"))]
    manual = [(name, body) for name, body in codes.items()
              if name.startswith("70.") and 10 <= int(name[3:5]) <= 25]

    def scan(cpu, boot=False, count=1):
        for _ in range(count):
            cpu.bits["M", 1924] = boot
            for _, body in guards + service + manual:
                cpu.execute(body)
            assert not cpu.transmissions
            assert not any(kind == "Y" and value for (kind, _), value in cpu.bits.items())

    def station(auto=False):
        cpu = LocalStation()
        cpu.regs["R", 2893] = 1
        cpu.bits.update({("M", bit): True for bit in (210, 102, 330, 331, 221, 200, 201, 202, 203)})
        cpu.bits.update({("X", bit): True for bit in range(1, 5)})
        cpu.bits["M", 300] = auto
        cpu.bits["M", 301] = not auto
        cpu.regs["R", 2300] = 1 if auto else 2
        scan(cpu, boot=True)
        assert cpu.regs["R", MARKER] == VERSION
        return cpu

    # A retained/stale mailbox at CPU start must be consumed without executing
    # a command. This also covers delayed clearing at the end of the boot scan.
    for auto in (False, True):
        for code in (0, 1, 2, *range(11, 15), *range(21, 25), 65535):
            for confirmation in (0, 123, 65535):
                cpu = station(auto)
                cpu.regs["D", COUNTER] = 123
                cpu.regs["D", AUTO_HOLD] = 1
                cpu.regs["R", PREPARE] = code
                cpu.regs["R", CONFIRM] = confirmation
                cpu.regs["R", PHASE] = 1
                cpu.regs["R", COMMAND] = 11
                cpu.regs["R", TICKET] = 123
                for relay in range(1897, 1905):
                    cpu.bits["M", relay] = True
                scan(cpu, boot=True)
                assert cpu.regs["R", PREPARE] == cpu.regs["R", CONFIRM] == 0
                assert cpu.regs["R", PHASE] == cpu.regs["R", COMMAND] == 0
                assert cpu.regs["R", TICKET] == cpu.regs["R", SOURCE_ID] == 0
                assert cpu.regs["D", COUNTER] == 123 and cpu.regs["D", AUTO_HOLD] == 1
                assert not any(cpu.bits.get(("M", relay), False) for relay in range(1897, 1905))
                scan(cpu, count=2)
                assert cpu.regs["D", COUNTER] == 123 and cpu.regs["D", AUTO_HOLD] == 1
                assert not any(cpu.bits.get(("M", relay), False) for relay in range(360, 364))

    def prepare(cpu, command):
        cpu.regs["R", PREPARE] = command
        scan(cpu)
        assert cpu.regs["R", PREPARE] == 0
        assert cpu.regs["R", PHASE] == 1
        assert cpu.regs["R", COMMAND] == command
        assert cpu.regs["R", SOURCE_ID] == 2
        return cpu.regs["R", TICKET]

    def confirm(cpu, ticket):
        cpu.regs["R", CONFIRM] = ticket
        scan(cpu)
        assert cpu.regs["R", CONFIRM] == 0
        return cpu.regs["R", PHASE]

    cpu = station()
    for heart in (100, 101, 65535, 0):
        cpu.regs["R", 2840] = heart
        scan(cpu)
        assert cpu.regs["R", ALIVE] == heart

    for index in range(4):
        cpu = station()
        ticket = prepare(cpu, 11 + index)
        assert confirm(cpu, ticket) == 5
        assert [cpu.bits.get(("M", 360 + n), False) for n in range(4)] == [n == index for n in range(4)]
        assert confirm(cpu, ticket) == 5  # No new command pulse in a terminal phase.
        ticket = prepare(cpu, 21 + index)
        assert confirm(cpu, ticket) == 5
        assert not cpu.bits.get(("M", 360 + index), False)
        cpu = station()
        cpu.regs["D", 3601 + index] = 1
        ticket = prepare(cpu, 11 + index)
        assert confirm(cpu, ticket) == 6
        assert not cpu.bits.get(("M", 360 + index), False)
        assert cpu.regs["R", REASON] == 3
        cpu = station()
        ticket = prepare(cpu, 11 + index)
        newer = prepare(cpu, 21 + index)
        assert newer != ticket
        assert confirm(cpu, ticket) == 1
        assert confirm(cpu, newer) == 5
        assert not cpu.bits.get(("M", 360 + index), False)

        # Addressed STOP preserves the other manual RUN requests and dominates
        # a held physical/HMI START until that START is released.
        cpu = station()
        for n in range(4):
            cpu.bits["M", 360 + n] = True
        cpu.bits["M", 380 + index] = True
        assert confirm(cpu, prepare(cpu, 21 + index)) == 5
        scan(cpu, count=5)
        assert [cpu.bits.get(("M", 360 + n), False) for n in range(4)] == [n != index for n in range(4)]
        cpu.bits["M", 380 + index] = False
        scan(cpu)
        cpu.bits["M", 380 + index] = True
        scan(cpu)
        assert cpu.bits["M", 360 + index]
        cpu = station()
        ticket = prepare(cpu, 11 + index)
        cpu.bits["M", 384 + index] = True
        scan(cpu)
        cpu.bits["M", 384 + index] = False
        assert confirm(cpu, ticket) == 6
        assert not cpu.bits.get(("M", 360 + index), False)

    cpu = station(auto=True)
    cpu.bits.update({("M", n): True for n in (*range(1200, 1204), *range(1210, 1214))})
    assert confirm(cpu, prepare(cpu, 2)) == 5
    assert cpu.regs["D", AUTO_HOLD] == 1
    assert all(not cpu.bits.get(("M", n), False) for n in (*range(1200, 1204), *range(1210, 1214)))
    scan(cpu, count=5)
    assert not cpu.bits["M", 320]
    assert confirm(cpu, prepare(cpu, 1)) == 5
    assert cpu.regs["D", AUTO_HOLD] == 0
    scan(cpu)
    assert cpu.bits["M", 320]
    cpu = station()
    ticket = prepare(cpu, 11)
    scan(cpu, count=302)
    assert cpu.regs["R", PHASE] == 6 and cpu.regs["R", REASON] == 4
    assert confirm(cpu, ticket) == 6
    cpu = station()
    ticket = prepare(cpu, 11)
    cpu.bits["M", 301] = False
    assert confirm(cpu, ticket) == 6
    for index in range(4):
        cpu = station()
        ticket = prepare(cpu, 11 + index)
        cpu.bits["M", 200 + index] = False
        scan(cpu)
        cpu.bits["M", 200 + index] = True
        assert confirm(cpu, ticket) == 6
        cpu = station()
        ticket = prepare(cpu, 11 + index)
        cpu.regs["R", 3784] = 1
        scan(cpu)
        assert confirm(cpu, ticket) == 6
        assert cpu.regs["R", REASON] == 5
    for relay in (210, 221):
        cpu = station()
        ticket = prepare(cpu, 11)
        cpu.bits["M", relay] = False
        scan(cpu)
        cpu.bits["M", relay] = True
        assert confirm(cpu, ticket) == 6
    for relay in (102, 330):
        cpu = station(auto=True)
        ticket = prepare(cpu, 1)
        cpu.bits["M", relay] = False
        scan(cpu)
        cpu.bits["M", relay] = True
        assert confirm(cpu, ticket) == 6
    for index in range(4):
        cpu = station()
        ticket = prepare(cpu, 11 + index)
        # The legacy common manual STOP must cancel a pending remote START
        # even when the operator releases it before confirmation.
        cpu.bits["M", 311] = True
        scan(cpu)
        cpu.bits["M", 311] = False
        assert confirm(cpu, ticket) == 6
        assert not cpu.bits.get(("M", 360 + index), False)
    cpu = station()
    cpu.regs["D", COUNTER] = 65534
    assert prepare(cpu, 11) == 65535
    assert confirm(cpu, 65535) == 5
    cpu.regs["R", PREPARE] = 12
    scan(cpu)
    assert cpu.regs["R", PHASE] == 6
    assert cpu.regs["D", COUNTER] == 65535
    for invalid in (3, 10, 15, 20, 25, 65535):
        cpu = station()
        cpu.regs["R", PREPARE] = invalid
        scan(cpu)
        assert cpu.regs["R", PHASE] == 6
        assert cpu.regs.get(("D", COUNTER), 0) == 0
    cpu = station()
    ticket = prepare(cpu, 11)
    scan(cpu, boot=True)
    assert cpu.regs["D", COUNTER] == ticket
    assert cpu.regs["R", PHASE] == 0
    assert prepare(cpu, 11) != ticket


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    check(parser.parse_args().project)
    print("PASS serialized command bytecode, original manual guards, four targets, STOP priority, expiry, boot and counter")

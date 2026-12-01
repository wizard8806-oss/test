"""Exercise the entire isolated receiver image, including real mailbox traces."""
import argparse
from pathlib import Path

from build_oshsky_cascade_r3 import network_inventory
from build_oshsky_remote_receiver import networks, validate, BENCH
from validate_drive_reset_r15 import Machine


def check(source, receiver):
    expected = networks(Path(source).read_bytes())
    _, rows, codes, _ = network_inventory(Path(receiver).read_bytes())
    assert [label for _, label in rows] == [label for label, _ in expected]
    for label, body in expected:
        assert codes[label.split(" | ")[0]] == body
        validate(body)

    def scan(cpu, boot=False, count=1):
        for _ in range(count):
            cpu.bits["M", 1924] = boot
            for _, body in expected:
                cpu.execute(body)
            assert not cpu.transmissions
            assert not any(kind == "Y" and value for (kind, _), value in cpu.bits.items())
            assert not any(kind == "D" for kind, _ in cpu.regs)

    for mode, commands in ((1, (1, 2)), (2, (*range(11, 15), *range(21, 25)))):
        cpu = Machine()
        scan(cpu, boot=True)
        assert cpu.regs["R", 3839] == BENCH
        cpu.regs["R", 3772] = mode
        for count, code in enumerate(commands, 1):
            cpu.regs["R", 3640] = code
            scan(cpu)
            assert cpu.regs["R", 3643] == 1
            ticket = cpu.regs["R", 3645]
            assert ticket == 2000+count
            cpu.regs["R", 3641] = ticket
            scan(cpu)
            assert cpu.regs["R", 3643] == 5
            assert cpu.regs["R", 3760] == code
            assert cpu.regs["R", 3761] == ticket
            assert cpu.regs["R", 3762] == count and cpu.regs["R", 3763] == count
            if code >= 11:
                pump = code % 10
                assert cpu.regs["R", 3764+pump] == int(code < 20)
            else:
                assert cpu.regs["R", 3771] == int(code == 2)
            # A stale confirmation is counted as received but never executes.
            old = dict(cpu.bits)
            cpu.regs["R", 3641] = ticket
            scan(cpu)
            assert [cpu.bits.get(("M", 360+i), False) for i in range(4)] == [old.get(("M", 360+i), False) for i in range(4)]
            # Trace count is independent of acceptance; start the next case with
            # its already-observed extra reception accounted for.
            cpu.regs["R", 3763] = count
    for blocked in range(1, 10):
        cpu = Machine()
        scan(cpu, boot=True)
        pump = blocked if blocked <= 4 else 1
        if blocked >= 8:
            cpu.regs["R", 3772] = 1
        cpu.regs["R", 3640] = 1 if blocked >= 8 else 10+pump
        scan(cpu)
        ticket = cpu.regs["R", 3645]
        cpu.regs["R", 3773] = blocked
        scan(cpu)
        cpu.regs["R", 3773] = 0
        cpu.regs["R", 3641] = ticket
        scan(cpu)
        assert cpu.regs["R", 3643] == 6
        assert not cpu.bits.get(("M", 360+pump-1), False)


    cpu = Machine()
    scan(cpu, boot=True)
    cpu.regs["R", 3611] = 10
    scan(cpu)
    assert cpu.regs["R", 3648] == cpu.regs["R", 2840] == 10
    cpu.regs["R", 3773] = 10
    cpu.regs["R", 3611] = 11
    scan(cpu)
    assert cpu.regs["R", 2840] == 11 and cpu.regs["R", 3648] == 10
    cpu.regs["R", 3773] = 0
    scan(cpu)
    assert cpu.regs["R", 3648] == 11


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("receiver", type=Path)
    args = parser.parse_args()
    check(args.source, args.receiver)
    print("PASS whole TEST_ONLY receiver: ten commands, four targets, mailbox counts, stale confirmation, guards, no Y/D/TX")

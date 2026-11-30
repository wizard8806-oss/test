"""Exercise the saved TEST_ONLY PLC image. The VM has no drive or hardware outputs."""
import argparse
from pathlib import Path

from build_cascade_r10 import bit, d, mov, r, w
from build_oshsky_reset_wire_receiver import receiver_networks, verify_instructions, verify_receiver
from validate_drive_reset_r15 import Machine


class Receiver(Machine):
    def put(self, address, value):
        if self.reg(address)[0] != "R":
            raise AssertionError("Receiver wrote outside its test registers")
        super().put(address, value)

    def mbus(self, *args):
        raise AssertionError("Receiver attempted a master transaction")


def exercise(raw):
    return exercise_networks(verify_receiver(raw))


def exercise_networks(networks):
    for _, code in networks:
        verify_instructions(code)
    for unsafe in (bit("OUT", 1, "Y"), bit("SET", 1, "Y"), mov(d(3600), 1),
                   mov(r(2100), 1), mov(r(2200), 0), w(0xf31b, r(3800), r(3810)),
                   w(0xf31a), w(0xfd81, 10, 0x390+2*33)):
        try:
            verify_instructions(unsafe)
        except ValueError:
            continue
        raise AssertionError("Unsafe instruction accepted in the isolated receiver")

    def scan(cpu, scans=1):
        for _ in range(scans):
            for _, code in networks:
                cpu.execute(code)
            cpu.bits["M", 1924] = False

    def boot():
        cpu = Receiver()
        cpu.bits["M", 1924] = True
        cpu.regs.update({("R", 3790): 1, ("R", 3791): 1001})
        scan(cpu, 12)
        assert cpu.regs["R", 3780] == 27429 and cpu.regs["R", 3610] == 27428
        assert cpu.regs["R", 3835] == cpu.regs["R", 3836] == 0
        assert cpu.regs["R", 3781] == 0 and cpu.regs["R", 3611] > 1
        alive = cpu.regs.get(("R", 2840), 0)
        assert alive == cpu.regs["R", 3611], "SCADA ResetLive needs its PLC heartbeat"
        scan(cpu, 20)
        assert cpu.regs.get(("R", 2840), 0) != alive, "SCADA freshness requires progression"
        return cpu

    for target in range(1, 5):
        for owner in (1, 2):
            cpu = boot()
            mailbox = 3790 + 2 * (owner - 1)
            trace = 3831 + 2 * (owner - 1)
            cpu.regs["R", mailbox] = target
            scan(cpu)
            assert [cpu.regs["R", n] for n in range(3781, 3785)] == [1, owner, target, 1001]
            assert cpu.regs["R", trace] == target and cpu.regs["R", trace + 4] == 1
            assert cpu.regs["R", mailbox] == 0
            other = 3793 if owner == 1 else 3791
            cpu.regs["R", other] = 1001
            scan(cpu)
            assert cpu.regs["R", 3781] == 1 and cpu.regs["R", other] == 0
            cpu.regs["R", mailbox + 1] = 1001
            scan(cpu)
            assert cpu.regs["R", trace + 1] == 1001 and cpu.regs["R", trace + 5] == 1
            assert cpu.regs["R", mailbox + 1] == 0
            scan(cpu, 20)
            assert cpu.regs["R", 3781] == 9 and cpu.regs["R", 3786] == 14
            assert cpu.regs["R", 3795 + target] == 0
            cpu.regs["R", mailbox + 1] = 1001
            scan(cpu)
            assert cpu.regs["R", 3781] == 9 and cpu.regs["R", 3784] == 1001
            assert not cpu.transmissions and not any(k[0] == "Y" for k in cpu.bits)

    cpu = boot()
    cpu.bits["Y", 1] = True
    cpu.regs["R", 3790] = 1
    scan(cpu)
    assert cpu.regs["R", 3781] == 6 and cpu.regs["R", 3786] == 13
    assert cpu.bits["Y", 1]
    cpu = boot()
    cpu.regs["R", 3790] = 4
    scan(cpu, 305)
    assert cpu.regs["R", 3781] == 6 and cpu.regs["R", 3786] == 4
    assert cpu.regs["R", 3835] == 1 and cpu.regs["R", 3836] == 0
    cpu.regs["R", 3791] = 1001
    scan(cpu)
    assert cpu.regs["R", 3781] == 6 and cpu.regs["R", 3832] == 1001
    cpu = boot()
    cpu.regs["R", 3790], cpu.regs["R", 3792] = 2, 3
    scan(cpu)
    assert [cpu.regs["R", n] for n in range(3781, 3785)] == [1, 1, 2, 1001]
    assert cpu.regs["R", 3795] == 1
    assert [cpu.regs["R", n] for n in (3831, 3833, 3835, 3837)] == [2, 3, 1, 1]
    return "Advancing PLC/fault heartbeats, 8 recipient/source combinations, boot, wrong owner, replay, movement, expiry, collision and 8 safety negatives passed"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, nargs="?")
    parser.add_argument("--model", action="store_true", help="Execute public bytecode only, without verifying a saved native PDW")
    args = parser.parse_args()
    if args.model:
        if args.project is not None:
            parser.error("Choose --model or a saved native project, not both")
        print("PUBLIC BYTECODE MODEL ONLY: no saved native file or physical channel verified")
        print(exercise_networks(receiver_networks()))
    elif args.project is not None:
        print(exercise(args.project.read_bytes()))
    else:
        parser.error("Supply a saved native project or explicitly choose --model")

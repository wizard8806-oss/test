"""Check local AUTO recovery with the existing physical STOP timer, offline."""
import argparse
from pathlib import Path
import struct

from build_cascade_r10 import bit, cmp, d
from build_oshsky_cascade_r3 import network_inventory
from build_oshsky_remote_control import AUTO_HOLD, LOCAL_AUTO_RELEASE, LOCAL_STOP_TIMER
from validate_drive_reset_r15 import Machine


def check(project=None):
    source = Path(project) if project else Path(__file__).resolve().parents[1] / "source/plc/station_MC_CM55_900G_04.pdw"
    part, _, codes, _ = network_inventory(source.read_bytes())
    keyed = {name.split(" | ")[0]: body for name, body in codes.items()}
    assert keyed["30.08"] == LOCAL_STOP_TIMER
    auto = keyed["30.05"]
    assert auto.endswith(bit("OUT", 320))
    if project:
        assert struct.unpack_from("<H", part["image"], 264)[0] >= 4, "Preserve the native r1h memory reserve"
        assert keyed["30.CMDL001"] == LOCAL_AUTO_RELEASE
        assert auto.endswith(cmp("AND", "=", d(AUTO_HOLD), 0) + bit("OUT", 320))
    else:
        auto = auto[:-2] + cmp("AND", "=", d(AUTO_HOLD), 0) + auto[-2:]

    def station():
        cpu = Machine()
        cpu.regs["D", AUTO_HOLD] = 1
        cpu.regs["D", 3605] = 123
        for relay in (300, 210, 102, 330):
            cpu.bits["M", relay] = True
        return cpu

    def scan(cpu):
        for body in (keyed["30.04"], auto, LOCAL_STOP_TIMER, LOCAL_AUTO_RELEASE):
            cpu.execute(body)
        assert cpu.regs["D", 3605] == 123
        assert not cpu.transmissions
        assert not any(kind == "Y" for kind, _ in cpu.bits)

    cpu = station()
    for _ in range(30):
        scan(cpu)
        assert cpu.regs["D", AUTO_HOLD] == 1 and not cpu.bits["M", 320]
    cpu.bits["M", 300] = False
    for _ in range(9):
        scan(cpu)
        assert cpu.regs["D", AUTO_HOLD] == 1 and not cpu.bits["M", 320]
    scan(cpu)
    assert cpu.regs["D", AUTO_HOLD] == 0 and not cpu.bits["M", 320]
    cpu.bits["M", 300] = True
    scan(cpu)
    assert cpu.bits["M", 320]

    for invalid, protected, manual in ((True, False, False), (False, True, False), (False, False, True)):
        cpu = station()
        cpu.bits["M", 300] = False
        cpu.bits["M", 301] = manual
        cpu.bits["M", 306] = invalid
        cpu.bits["M", 210] = not protected
        for _ in range(30):
            scan(cpu)
            assert cpu.regs["D", AUTO_HOLD] == 1 and not cpu.bits["M", 320]

    # Restart while AUTO is selected must not release the retained remote STOP,
    # even if a stale timer bit is present before the original timer rung runs.
    cpu = station()
    cpu.bits["T", 51] = True
    cpu.timers["T", 51] = 10
    scan(cpu)
    assert cpu.regs["D", AUTO_HOLD] == 1 and not cpu.bits["M", 320]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, nargs="?", help="Optional newly saved native candidate")
    args = parser.parse_args()
    check(args.project)
    print("PASS", "saved native bytecode" if args.project else "public bytecode model",
          "local STOP-to-AUTO, stable STOP timer, invalid selector, protection, MANUAL, retained hold and no drive writes")

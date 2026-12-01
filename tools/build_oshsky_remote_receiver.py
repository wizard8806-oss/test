"""Non-actuating TEST_ONLY receiver for the saved native r1h command service.

No Y output, Modbus worker or D-register write is permitted. Its simulated
physical mode/guard live at R3772/R3773. The retained production command words
are replaced with test R3770/R3771; this receiver is not a cold-retentive proof.
"""
import argparse
import hashlib
from pathlib import Path
import struct

from build_cascade_r10 import add, bit, cmp, d, mov, r, w
from build_drive_reset_r15 import bit as contact
from build_oshsky_cascade_r3 import network_inventory, u16
from build_oshsky_remote_control import program, COUNTER, AUTO_HOLD
from build_oshsky_reset_wire_receiver import (
    receiver_networks as reset_networks, assemble_receiver, WRITABLE_R,
)

SOURCE = "22c83a91e69c62eabb1241504535318a2bda038f0e73c6520c4b0bacc8832796"
BENCH = 21572
ALWAYS = w(0x4fe8)
REGISTERS = {*WRITABLE_R, *range(3640, 3650), *range(3760, 3769),
             *range(3770, 3774), 2300, 2306, 2508, 2509, *range(2504, 2508),
             *range(2510, 2514), *range(3120, 3126)}
RELAYS = {*range(1748, 1912), 102, 210, 221, 300, 301, 310, 311, 313, 320, 321, 330, 331, 366,
          *range(200, 204), *range(360, 364), *range(380, 388),
          *range(1200, 1204), *range(1210, 1214)}


def validate(code):
    """Decode each instruction before accepting its destination or output."""
    words = [v for v, in struct.iter_unpack(">H", code)]
    pos = 0
    while pos < len(words):
        op = words[pos]
        if op in (0xf67f, 0xf47f):
            size = 4
        elif op in (0xf5ac, 0xf4ac, 0xf462, 0xf6c6):
            size = 3 if op in (0xf5ac, 0xf4ac) else 4
            assert words[pos+size-1] in {r(n) for n in REGISTERS}, "Non-test word write"
        elif op == 0xfd81:
            assert words[pos+2] in {0x390+2*n for n in (123, 124, 126, 127)}
            size = 3
        elif op in (0xc400, 0x6400):
            size = 1
        elif op >> 12 in range(4, 12):
            size = 1
        elif op >> 12 in (0, 1, 12):
            assert op & 4095 in {0x810+n for n in RELAYS}, f"Non-test bit output {op:04x}"
            size = 1
        else:
            raise ValueError(f"Forbidden receiver instruction: {op:04x}")
        pos += size
    assert pos == len(words)


def networks(source):
    _, _, actual, _ = network_inventory(source)
    result = []

    def emit(label, code):
        try:
            validate(code)
        except AssertionError as error:
            raise ValueError(label+": "+str(error)) from error
        result.append((f"65.CRT{len(result)+1:03d} | {label}", code))

    boot = bit("ORG", 1924)
    # Legacy reset tests remain available, but the distinct bench marker makes
    # it impossible to mistake this image for the previously checked receiver.
    for label, code in reset_networks():
        if "TEST_ONLY_CONTRACT_3839" in label:
            code = ALWAYS+mov(r(3839), BENCH)
        emit(label.split(" | ")[1], code)
    for register, value in ((3770, 2000), (3771, 0), (3772, 2), (3773, 0),
                            (3760, 0), (3761, 0), (3762, 0), (3763, 0)):
        emit("TEST_ONLY_INITIAL_R"+str(register), boot+mov(r(register), value))
    for relay in (*range(360, 364), *range(380, 388)):
        emit("TEST_ONLY_CLEAR_M"+str(relay), boot+bit("RST", relay))
    for i in range(4):
        # This boot initialisation affects only the receiver's R test bank.
        emit("TEST_ONLY_INITIAL_READY", boot+mov(r(3827+i), 0))
        emit("TEST_ONLY_INPUT_X_ALIAS", ALWAYS+bit("OUT", 1887+i))
        emit("TEST_ONLY_PUMP_PERMIT", cmp("ORG", "<>", r(3773), i+1)+bit("OUT", 200+i))
    for mode, relay in ((1, 300), (2, 301)):
        emit("TEST_ONLY_PHYSICAL_MODE", cmp("ORG", "=", r(3772), mode)+bit("OUT", relay))
    for mode, state in ((0, 0), (1, 10), (2, 20)):
        emit("TEST_ONLY_MODE_VIEW", cmp("ORG", "=", r(3772), mode)+mov(r(2300), state))
    emit("TEST_ONLY_BASE_PERMIT", ALWAYS+bit("OUT", 331))
    for blocked, relay in ((8, 102), (9, 330)):
        emit("TEST_ONLY_AUTO_PERMIT", cmp("ORG", "<>", r(3773), blocked)+bit("OUT", relay))
    emit("TEST_ONLY_COMMON_MANUAL_STOP", cmp("ORG", "=", r(3773), 7)+bit("OUT", 311))
    for blocked, relay in ((5, 210), (6, 221)):
        emit("TEST_ONLY_GUARD", cmp("ORG", "<>", r(3773), blocked)+bit("OUT", relay))
    for reg, value in ((2509, 27401), (3120, 27402), (2306, 0)):
        emit("TEST_ONLY_TELEMETRY_CONTRACT", ALWAYS+mov(r(reg), value))
    for reg in (2508, 3125):
        emit("TEST_ONLY_CLOCK_ALIAS", ALWAYS+mov(r(reg), r(3611), False))
    for i in range(4):
        emit("TEST_ONLY_CURRENT", ALWAYS+mov(r(2504+i), 0))
        emit("TEST_ONLY_QUALITY", ALWAYS+mov(r(2510+i), 1))
    for i, reg in enumerate((3640, 3641)):
        gate = cmp("ORG", "<>", r(reg), 0)+bit("ANDN", 1924)
        emit("TEST_ONLY_CAPTURE_MAIL", gate+mov(r(3760+i), r(reg), False))
        emit("TEST_ONLY_COUNT_MAIL", gate+add(r(3762+i), r(3762+i), r(2893)))
    remap = {d(COUNTER): r(3770), d(AUTO_HOLD): r(3771),
             **{d(3601+i): r(3827+i) for i in range(4)}}

    def mapped(code):
        words = []
        for value, in struct.iter_unpack(">H", code):
            value = remap.get(value, value)
            if value >> 12 in range(4, 12):
                for i in range(4):
                    if value & 4095 == int.from_bytes(contact("ORG", i+1, "X"), "big") & 4095:
                        value = value & 0xf000 | (0x810+1887+i)
                        break
            words.append(value)
        return w(*words)

    keys = {key.split(" | ")[0]: key for key in actual}
    for key in ("30.05", "30.07"):
        emit("NATIVE_"+key, mapped(actual[keys[key]]))
    for label, expected in program():
        key = label.split(" | ")[0]
        if actual[keys[key]] != expected:
            raise ValueError("Saved native command service differs")
        body = mapped(expected)
        if label.split(" | ")[1] == "PUBLISH_SERVICE_HEARTBEAT":
            # Freeze only this service clock while the common clock keeps moving.
            body = cmp("ORG", "<>", r(3773), 10) + body[2:]
        emit(label.split(" | ")[1], body)
    for key in (f"70.{i:02d}" for i in range(10, 26)):
        emit("NATIVE_"+key, mapped(actual[keys[key]]))
    for i in range(4):
        emit("TEST_ONLY_LOGICAL_DEMAND_ZERO", ALWAYS+mov(r(3765+i), 0))
        emit("TEST_ONLY_LOGICAL_DEMAND_ONE", bit("ORG", 360+i)+mov(r(3765+i), 1))
    return result


def build(raw):
    if hashlib.sha256(raw).hexdigest() != SOURCE:
        raise ValueError("Expected the independently reopened native r1h")
    nets = networks(raw)
    output = assemble_receiver(raw, nets, validate)
    part, rows, codes, _ = network_inventory(output)
    assert len(rows) == len(nets)
    assert [label for _, label in rows] == [label for label, _ in nets]
    for label, expected in nets:
        assert codes[label.split(" | ")[0]] == expected
        validate(expected)
    end = u16(part["image"], 270)
    assert part["image"][512:end] == b"".join(code for _, code in nets)+w(0xffff)
    assert part["image"][end:] == b"\xff"*(len(part["image"])-end)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if "TEST_ONLY" not in args.output.stem:
        parser.error("TEST_ONLY name required")
    with args.output.open("xb") as out:
        out.write(build(args.source.read_bytes()))

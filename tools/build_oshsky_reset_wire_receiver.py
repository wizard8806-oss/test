"""Build the isolated TEST_ONLY HMI–PLC receiver from Oshsky's saved native r1.

The only complete transaction is reconciliation of a synthetic, already-clear
drive. The r1 offer, ticket, owner checks and mailbox drain run on the PLC.
PLC and fault heartbeats share one synthetic clock so both operator interfaces
can observe progression. There are no fieldbus workers, output coils or writes
to retentive D registers.
"""
import argparse
import hashlib
from pathlib import Path
import struct

from build_cascade_r10 import add, cmp, d, mov, r, w
from build_drive_reset_r15 import bit, timer
from build_manual_no_sensor_pdw import pack_record, u16, word_sum
from build_oshsky_cascade_r3 import network_inventory
from build_oshsky_selective_reset import ALL, COUNTER, INHIBIT, program


R1_SHA256 = "021459eccf1987c7d1cc88928cbdfdc79ab7592bd817e00e34f0834b06c5ef8c"
TRACE_WORDS = range(3831, 3839)  # Four last words, then four reception counts.
BENCH_ID = 0x5442
WRITABLE_R = {2329, 2554, 2840, 2893, *range(2500, 2504), *range(3610, 3628),
              *range(3780, 3800), *range(3819, 3840)}
WRITABLE_R.update(2800 + 8*pump + index for pump in range(4) for index in (0, 1, 3))
WORD_DESTINATIONS = {r(n) for n in WRITABLE_R}


def selected_service():
    """Select r1's request/reconciliation logic, excluding motor and cascade workers."""
    service = program()
    labels = [label.split(" | ")[1] for label, _ in service]
    kept = set(labels[:labels.index("RECONCILE_WITHOUT_WRITE") + 1])
    kept.difference_update({"BOOT_TABLE", "BOOT_TABLE_6", "BUS_WATCHDOG"})
    kept.update({"POST_ECHO_SEQUENCE", "OWN_NEW_SAMPLE", "RECONCILED_ZERO", "MAY_REJOIN",
                 "READBACK_TIMEOUT", "READBACK_LOST", "MOVED_DURING_READBACK", "TARGET_UNSAFE_DEFAULT"})
    for label, body in service:
        name = label.split(" | ")[1]
        if name in kept or name.endswith(("_RETURN_TO_QUEUE", "_LOST_STOP")):
            yield label, body


def receiver_networks():
    nets = []

    def emit(name, code):
        nets.append((f"65.CTB{len(nets)+1:03d} | {name}", code))

    def write(condition, address, value):
        return condition + mov(r(address), value)

    boot = bit("ORG", 1924)
    # A test ticket and four test inhibits live only in the test R bank.
    emit("TEST_ONLY_COUNTER", write(boot, 3826, 1000))
    for n in range(3827, 3831):
        emit(f"TEST_ONLY_INITIAL_INHIBIT_{n}", write(boot, n, 1))
    for n in TRACE_WORDS:
        emit(f"TEST_ONLY_CLEAR_TRACE_{n}", write(boot, n, 0))
    emit("TEST_ONLY_NO_PENDING_WORKER", boot + bit("RST", 1828))
    for n, value in ((3839, BENCH_ID), (2554, 32), (2329, 27110), (3610, 27428), (2893, 1)):
        emit(f"TEST_ONLY_CONTRACT_{n}", write(ALL, n, value))
    emit("TEST_ONLY_INITIAL_CLOCK", write(boot, 3611, 1))
    emit("TEST_ONLY_ONE_SECOND_CLOCK", bit("ORGN", 123, "T") + timer(123, 10))
    emit("TEST_ONLY_ADVANCE_CLOCK", bit("ORG", 123, "T") + add(r(3611), r(3611), r(2893)))
    emit("TEST_ONLY_POSITIVE_SEQUENCE", write(cmp("ORG", "=", r(3611), 0), 3611, 1))
    emit("TEST_ONLY_PLC_HEARTBEAT", ALL + mov(r(2840), r(3611), False))
    for i in range(4):
        for n, value in ((3612+i, 0), (3616+i, 1), (2800+8*i, 3), (2801+8*i, 0),
                         (2803+8*i, 0), (2500+i, 0)):
            emit(f"TEST_ONLY_P{i+1}_R{n}", write(ALL, n, value))
        for n in (3620+i, 3624+i):
            emit(f"TEST_ONLY_P{i+1}_SAMPLE_{n}", ALL + mov(r(n), r(3611), False))
        emit(f"TEST_ONLY_P{i+1}_OWN_QUALITY", ALL + bit("OUT", 1748+i))
    for i in range(4):
        gate = cmp("ORG", "<>", r(3790+i), 0) + bit("ANDN", 1924)
        emit(f"TEST_ONLY_CAPTURE_{3790+i}", gate + mov(r(3831+i), r(3790+i), False))
        emit(f"TEST_ONLY_COUNT_{3790+i}", gate + add(r(3835+i), r(3835+i), r(2893)))

    remap = {d(COUNTER): r(3826), **{d(INHIBIT+i): r(3827+i) for i in range(4)}}
    for label, body in selected_service():
        words = [remap.get(value, value) for value, in struct.iter_unpack(">H", body)]
        emit(label.split(" | ")[1], w(*words))
    return nets


def verify_instructions(code):
    """Allow comparisons, internal contacts, selected word arithmetic and timers only."""
    words = [v for v, in struct.iter_unpack(">H", code)]
    offset = 0
    while offset < len(words):
        op = words[offset]
        if op in (0xf67f, 0xf47f):  # Comparison
            size = 4
        elif op in (0xf5ac, 0xf4ac, 0xf462, 0xf6c6):  # MOV, ADD, word AND
            size = 3 if op in (0xf5ac, 0xf4ac) else 4
            dest = words[offset+size-1]
            if dest not in WORD_DESTINATIONS:
                raise ValueError("Destination outside the TEST_ONLY register allocation")
        elif op == 0xfd81 and words[offset+2] in (0x390+2*n for n in (123, 124, 126)):
            size = 3
        elif op in (0xc400, 0x6400):  # Native TR0 for parallel outputs
            size = 1
        elif op >> 12 in (4, 5, 6, 7, 8, 9, 10, 11):  # Read contact
            size = 1
        elif op >> 12 in (0, 1, 12) and 0x810+1748 <= (op & 4095) <= 0x810+1886:
            size = 1
        else:
            raise ValueError(f"Forbidden TEST_ONLY instruction or output 0x{op:04x}")
        offset += size
    if offset != len(words):
        raise ValueError("Incomplete receiver instruction")


def verify_receiver(raw):
    part, rows, codes, _ = network_inventory(raw)
    nets = receiver_networks()
    image = part["image"]
    end = u16(image, 270)
    if rows[0][0] != 512 or u16(image, 268) != end or [label for _, label in rows] != [s for s, _ in nets]:
        raise ValueError("Expected a dedicated receiver with one main program")
    bodies = []
    for label, expected in nets:
        actual = codes[label.split(" | ")[0]]
        if actual != expected:
            raise ValueError("Unexpected receiver network: " + label)
        verify_instructions(actual)
        bodies.append(actual)
    if image[512:end] != b"".join(bodies) + w(0xffff) or image[end:] != b"\xff"*(len(image)-end):
        raise ValueError("Additional executable data in TEST_ONLY image")
    return nets


def build(raw):
    if hashlib.sha256(raw).hexdigest() != R1_SHA256:
        raise ValueError("Expected the independently reopened Oshsky r1 PDW")
    part, _, source, _ = network_inventory(raw)
    for label, body in selected_service():
        if source[label.split(" | ")[0]] != body:
            raise ValueError("Saved r1 differs from its selected service network")
    result = assemble_receiver(raw, receiver_networks(), verify_instructions)
    verify_receiver(result)
    return result


def assemble_receiver(raw, nets, validate_instruction):
    """Replace one saved main program with a caller-validated isolated receiver."""
    part, _, _, _ = network_inventory(raw)
    image = bytearray(part["image"])
    old_end = u16(image, 270)
    if u16(image, 268) != old_end or image[old_end-2:old_end] != w(0xffff):
        raise ValueError("Unexpected r1 main program layout")
    pc = 512
    labels = bytearray()
    for label, body in nets:
        validate_instruction(body)
        text = (label + "\r\n").encode("ascii")
        labels.extend(pack_record(0x1002, struct.pack("<HH", pc, len(text)) + text))
        image[pc:pc+len(body)] = body
        pc += len(body)
    end = pc + 2
    if end >= old_end:
        raise ValueError("Receiver exceeds expected program capacity")
    image[pc:] = b"\xff"*(len(image)-pc)
    freed = (old_end-end)//2
    struct.pack_into("<HH", image, 262, u16(image, 262)-freed, u16(image, 264)+freed)
    struct.pack_into("<HH", image, 268, end, end)
    change = word_sum(image[256:512]) - word_sum(part["image"][256:512])
    struct.pack_into("<HH", image, 200, (u16(image, 200)+change) & 65535, word_sum(image[512:end]))
    encoded = bytes(value ^ part["key"][i % len(part["key"])] for i, value in enumerate(image))
    output = bytearray(raw[:part["first"]+4] + encoded + raw[part["second"]:part["checksum"]])
    output.extend(struct.pack("<H", (sum(encoded)+sum(part["payload"])) & 65535))
    inserted = False
    for kind, _, original in part["records"]:
        if kind in (0x1001, 0x1002):
            if not inserted:
                output.extend(labels)
                inserted = True
        else:
            output.extend(original)
    return bytes(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if "TEST_ONLY" not in args.output.stem or args.output.suffix.lower() != ".pdw":
        parser.error("Use a new TEST_ONLY .pdw filename")
    result = build(args.source.read_bytes())
    with args.output.open("xb") as out:
        out.write(result)

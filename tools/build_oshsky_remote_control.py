"""Build an offline Oshsky command candidate from the saved no-CL50 native file."""
import argparse
import hashlib
import json
from pathlib import Path
import struct

from build_cascade_r10 import add, bit, cmp, d, mov, r, w
from build_drive_reset_r15 import bit as contact, timer
from build_oshsky_cascade_r3 import assemble, network_inventory
from build_oshsky_without_cl50 import remove_reviewed_networks

SOURCE = "0e3ad77fcc6f8b2fb3f0ef2747d25d31f590fcee57346a7451e0ef68e6388a46"
VERSION = 27432
PREPARE, CONFIRM, MARKER, PHASE, COMMAND, TICKET, REASON, SOURCE_ID, ALIVE, SNAP = range(3640, 3650)
COUNTER, AUTO_HOLD = 3605, 3606
MATCH = 1895
START_BITS = tuple(range(1897, 1901))
STOP_BITS = tuple(range(1901, 1905))
CODES = (1, 2, 11, 12, 13, 14, 21, 22, 23, 24)
ALL = w(0x4fe8)
LOCAL_STOP_TIMER = bit("ORG", 305) + bit("ANDN", 306) + bit("AND", 210) + timer(51, 10)
LOCAL_AUTO_RELEASE = contact("ORG", 51, "T") + mov(d(AUTO_HOLD), 0)


def program(compact_boot_mailboxes=False):
    rows = []
    gate_cache = 1909

    def emit(label, code):
        rows.append((f"65.CMD{len(rows)+1:03d} | {label}", code))

    def actions(label, gate, *operations):
        nonlocal gate_cache
        comparisons = sum(gate[index:index+2] in (w(0xf47f), w(0xf67f))
                          for index in range(0, len(gate), 2))
        if comparisons >= 3 and len(operations) > 1:
            if gate_cache > 1911:
                raise ValueError("No reviewed scan-local gate cache remains")
            emit(label + "_GATE", gate + bit("OUT", gate_cache))
            gate = bit("ORG", gate_cache)
            gate_cache += 1
        if len(gate) == 2:
            for index, operation in enumerate(operations):
                emit(label + str(index), gate + operation)
            return
        # Native TR0 branching shares the same gate for all parallel outputs.
        for offset in range(0, len(operations), 6):
            group = operations[offset:offset+6]
            body = group[0]
            if len(group) > 1:
                body = w(0xc400, 0x8fea) + body + b"".join(w(0x6400) + op for op in group[1:])
            emit(label + str(offset), gate + body)

    def eq(mode, reg, value):
        return cmp(mode, "=", r(reg), value)

    def put(reg, value):
        return mov(r(reg), value)

    def copy(dst, src):
        return mov(r(dst), r(src), False)

    boot = bit("ORG", 1924)
    # MARKER/ALIVE are assigned unconditionally below. START pulses are also
    # cleared on every scan before command evaluation. SNAP is initialised by
    # every accepted PREPARE before the next pending-state check. Do not duplicate
    # these writes in the boot branch. PREPARE/CONFIRM are consumed at the end
    # of every scan, including boot; both acceptance gates exclude M1924, so a
    # stale boot mailbox cannot execute before this unconditional consumption.
    # The default preserves the already verified receiver r5 bytecode. Only the
    # new production build opts into the equivalent, tested compact boot path.
    boot_excluded = (MARKER, ALIVE, SNAP)
    if compact_boot_mailboxes:
        boot_excluded += (PREPARE, CONFIRM)
    actions("BOOT_VOLATILE", boot,
            *(put(reg, 0) for reg in range(PREPARE, SNAP + 1)
              if reg not in boot_excluded),
            *(bit("RST", relay) for relay in STOP_BITS))
    emit("VERSION", ALL + put(MARKER, VERSION))
    emit("PUBLISH_SERVICE_HEARTBEAT", ALL + mov(r(ALIVE), r(2840), False))
    for relay in START_BITS:
        emit("CLEAR_START_PULSE", ALL + bit("RST", relay))
    for index, relay in enumerate(STOP_BITS):
        # A held local START cannot undo a simultaneous remote STOP next scan.
        emit("RELEASE_STOP_AFTER_LOCAL_START_RELEASE", bit("ORGN", 380 + index) + bit("RST", relay))
    emit("CONFIRM_TIMEOUT", eq("ORG", PHASE, 1) + timer(127, 300))
    actions("EXPIRED", contact("ORG", 127, "T"), put(PHASE, 6), put(REASON, 4))
    emit("COMMAND_PHYSICAL_AUTO", bit("ORG", 300) + cmp("AND", "<", r(COMMAND), 3)
         + bit("OUT", 1908))
    emit("COMMAND_PHYSICAL_MANUAL", bit("ORG", 301) + cmp("AND", ">", r(COMMAND), 10)
         + bit("SET", 1908))
    actions("MODE_CHANGED", eq("ORG", PHASE, 1) + bit("ANDN", 1908),
            put(PHASE, 6), put(REASON, 2))
    # M1908 is no longer needed by MODE_CHANGED. Reuse this scan-local gate
    # for the common START permission; AUTO adds its existing M102/M330 checks.
    emit("PENDING_START_COMMON_PERMIT", bit("ORG", 102) + bit("AND", 330)
         + bit("OR", 301) + bit("AND", 210) + bit("ANDN", 311) + bit("OUT", 1908))
    start_pending = (eq("ORG", PHASE, 1) + cmp("AND", "<>", r(COMMAND), 2)
                     + cmp("AND", "<", r(COMMAND), 21))
    actions("RESET_INVALIDATES_START", start_pending
            + cmp("AND", "<>", r(SNAP), r(3784), False), put(PHASE, 6), put(REASON, 5))
    actions("COMMON_PROTECTION_INVALIDATES_START", start_pending + bit("ANDN", 1908),
            put(PHASE, 6), put(REASON, 3))
    actions("MANUAL_PERMIT_INVALIDATES_START", eq("ORG", PHASE, 1)
            + cmp("AND", ">", r(COMMAND), 10) + cmp("AND", "<", r(COMMAND), 21)
            + bit("ANDN", 221), put(PHASE, 6), put(REASON, 3))
    for index in range(4):
        emit("PENDING_PUMP_START_PERMIT", bit("ORG", 200 + index)
             + bit("ANDN", 384 + index) + bit("OUT", 1908))
        actions("PUMP_PROTECTION_INVALIDATES_START", eq("ORG", PHASE, 1)
                + eq("AND", COMMAND, 11 + index) + bit("ANDN", 1908),
                put(PHASE, 6), put(REASON, 3))
    # Only IDLE/terminal accepts a new request. A matching STOP may replace START.
    idle = cmp("ORG", "<>", r(PHASE), 1)
    # Keep OR expressions as separately checked networks instead of nested TRs.
    # M1905 is a scan-local gate, never an external command or a hardware output.
    emit("NEW_REQUEST_IDLE", idle + bit("OUT", 1905))
    emit("NEW_REQUEST_AUTO_STOP", eq("ORG", PREPARE, 2) + bit("SET", 1905))
    for index in range(4):
        emit("NEW_REQUEST_MATCHING_STOP", eq("ORG", PREPARE, 21 + index)
             + eq("AND", COMMAND, 11 + index) + bit("SET", 1905))
    incoming = bit("ORG", 1905) + cmp("AND", "<>", r(PREPARE), 0) + bit("ANDN", 1924)
    actions("PREPARE_DEFAULT_REJECTION", incoming, put(PHASE, 6), put(REASON, 1))
    valid = eq("ORG", PREPARE, CODES[0])
    for code in CODES[1:]:
        valid += eq("OR", PREPARE, code)
    emit("VALID_COMMAND", valid + bit("OUT", 1906))
    condition = incoming + bit("AND", 1906) + cmp("AND", "<>", d(COUNTER), 65535)
    emit("PREPARE_GRANT", condition + bit("OUT", 1907))
    emit("NEXT_TICKET", bit("ORG", 1907) + add(d(COUNTER), d(COUNTER), r(2893)))
    actions("PREPARE_ACCEPT", bit("ORG", 1907),
            copy(COMMAND, PREPARE), mov(r(TICKET), d(COUNTER), False),
            put(SOURCE_ID, 2), put(REASON, 0), put(PHASE, 1),
            copy(SNAP, 3784))
    emit("MATCHED_CONFIRM", eq("ORG", PHASE, 1) + cmp("AND", "<>", r(CONFIRM), 0)
         + cmp("AND", "=", r(CONFIRM), r(TICKET), False) + bit("ANDN", 1924)
         + bit("OUT", MATCH))
    actions("CONFIRM_DEFAULT_REJECTION", bit("ORG", MATCH), put(PHASE, 6), put(REASON, 3))

    def accepted(label, gate, *operations):
        actions(label, bit("ORG", MATCH) + gate, *operations, put(PHASE, 5), put(REASON, 0))

    accepted("AUTO_START", eq("AND", COMMAND, 1) + bit("AND", 300)
             + bit("AND", 210) + bit("AND", 102) + bit("AND", 330), mov(d(AUTO_HOLD), 0))
    accepted("AUTO_STOP", eq("AND", COMMAND, 2) + bit("AND", 300), mov(d(AUTO_HOLD), 1),
             bit("RST", 320), *(bit("RST", n) for n in (*range(1200, 1204), *range(1210, 1214))))
    for index in range(4):
        accepted("MANUAL_START", eq("AND", COMMAND, 11 + index)
                 + bit("AND", 321) + bit("AND", 221) + bit("AND", 200 + index)
                 + bit("ANDN", 384 + index) + cmp("AND", "=", d(3601 + index), 0),
                 bit("SET", START_BITS[index]))
        accepted("MANUAL_STOP", eq("AND", COMMAND, 21 + index) + bit("AND", 301),
                 bit("SET", STOP_BITS[index]))
    actions("CONSUME_MAILBOX", ALL, put(PREPARE, 0), put(CONFIRM, 0))
    return rows


def build(source):
    raw = Path(source).read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCE:
        raise ValueError("Expected the reviewed native no-CL50 save")
    _, _, initial_codes, _ = network_inventory(raw)
    packet_initializers = {name: body for name, body in initial_codes.items()
                           if name.startswith(tuple(f"96.L{n:03d} | BOOT_D" for n in range(56, 74)))}
    if len(packet_initializers) != 18 or sum(map(len, packet_initializers.values())) != 144:
        raise ValueError("External packet bootstrap differs")
    raw, cleanup = remove_reviewed_networks(raw, packet_initializers)
    part, rows, codes, bounds = network_inventory(raw)
    words = struct.unpack(f">{(len(part['image'])-512)//2}H", part["image"][512:])
    allocated = {r(n) for n in range(PREPARE, SNAP + 1)} | {d(COUNTER), d(AUTO_HOLD)}
    if not 0 <= PREPARE <= SNAP <= 3839:
        raise ValueError("Commands require general-purpose R registers")
    if allocated & set(words):
        raise ValueError("Command register allocation is occupied")
    for body in codes.values():
        instructions = struct.unpack(f">{len(body)//2}H", body)
        for index, opcode in enumerate(instructions[:-3]):
            if opcode == 0xf4ce:
                destination, count = instructions[index + 2:index + 4]
                if any(destination <= address <= destination + 2 * count for address in allocated):
                    raise ValueError("Existing block transfer writes command storage")
    for relay in (MATCH, *START_BITS, *STOP_BITS, 1905, 1906, 1907, 1908, 1909, 1910, 1911):
        if any(word & 4095 == 0x810 + relay and word >> 12 in range(13) for word in words):
            raise ValueError(f"Command relay M{relay} is occupied")
    if 0x390 + 2 * 127 in words:
        raise ValueError("Command timeout timer is occupied")
    keys = {key.split(" | ")[0]: key for key in codes}
    if codes[keys["30.07"]] != bytes.fromhex("493d88e28fe2895bc951"):
        raise ValueError("M321 must remain the original physical MANUAL/protection permit")
    if (codes[keys["30.04"]] != bit("ORGN", 300) + bit("ANDN", 301) + bit("OUT", 305)
            or codes[keys["30.08"]] != LOCAL_STOP_TIMER):
        raise ValueError("Local AUTO recovery requires the reviewed valid-STOP timer T51")
    edits = {}
    auto = keys["30.05"]
    assert codes[auto].endswith(bit("OUT", 320))
    edits[auto] = codes[auto][:-2] + cmp("AND", "=", d(AUTO_HOLD), 0) + codes[auto][-2:]
    for index in range(4):
        start = keys[f"70.{10+index}"]
        stop = keys[f"70.{21+index}"]
        assert codes[start].startswith(bit("ORG", 380 + index))
        assert codes[stop] == bit("ORG", 384 + index) + bit("RST", 360 + index)
        edits[start] = (bit("ORG", 380 + index) + bit("OR", START_BITS[index])
                        + codes[start][2:-2] + bit("ANDN", STOP_BITS[index]) + codes[start][-2:])
        edits[stop] = bit("ORG", 384 + index) + bit("OR", STOP_BITS[index]) + codes[stop][2:]
    output, added, delta, free = assemble(raw, part, rows, codes, bounds, edits, {
        keys["30.09"]: [("30.CMDL001 | LOCAL_STOP_RELEASE_REMOTE_HOLD", LOCAL_AUTO_RELEASE)],
        keys["70.10"]: program(compact_boot_mailboxes=True),
    })
    return output, {"sourceSHA256": SOURCE, "candidateSHA256": hashlib.sha256(output).hexdigest(),
                    "addedWords": delta // 2, "freeWords": free // 2,
                    "marker": VERSION, "commandRange": [PREPARE, SNAP],
                    "retainedWords": [COUNTER, AUTO_HOLD], "addedNetworks": len(added),
                    "localAutoRecovery": "confirmed physical STOP, then AUTO; protections preserved",
                    "localAutoReleaseWords": len(LOCAL_AUTO_RELEASE) // 2,
                    "packetBootstrapWordsRemoved": cleanup["removedWords"],
                    "hardwareObserved": False, "nativeF8Observed": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    if any(path.exists() for path in (args.output, args.report)):
        parser.error("New output and report required")
    output, report = build(args.source)
    args.output.write_bytes(output)
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    print(report)

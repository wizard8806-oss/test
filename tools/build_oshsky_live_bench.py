"""Explicitly ACTUATING single-drive bench, using the user-selected M900G map.

Not receiver r5 and not a production controller. One Port3 FUN150, fixed slave1,
fixed command/register whitelist, monotonically increasing request IDs. A RUN
request automatically reads, sends STOP, and reads again; RESET never starts.
"""
import hashlib
import struct

from build_cascade_r10 import add, bit, cmp, mov, r, w
from build_drive_reset_r15 import bit as contact, timer
from build_oshsky_reset_wire_receiver import assemble_receiver

SOURCE = "22c83a91e69c62eabb1241504535318a2bda038f0e73c6520c4b0bacc8832796"
MARKER = 21573
# token: (FUN150 operation, word count, local R, one-based remote, value)
JOBS = {
    10: (1, 1, 3560, 61441, None),
    20: (1, 7, 3540, 4097, None),
    30: (3, 1, 3570, 3, 6),
    35: (1, 7, 3540, 4097, None),
    40: (3, 1, 3570, 3, 7),
    50: (1, 7, 3540, 4097, None),
    55: (1, 1, 3560, 61441, None),
    60: (3, 1, 3570, 61441, 2),
    65: (1, 1, 3560, 61441, None),
    66: (1, 7, 3540, 4097, None),
    70: (3, 1, 3570, 3, 1),
    80: (1, 7, 3540, 4097, None),
    90: (3, 1, 3570, 3, 6),
    100: (1, 7, 3540, 4097, None),
    105: (1, 7, 3540, 4097, None),
    110: (3, 1, 3570, 3, 7),
    120: (1, 7, 3540, 4097, None),
    130: (3, 1, 3570, 61441, "restore"),
    140: (1, 1, 3560, 61441, None),
    150: (1, 7, 3540, 4097, None),
}
FOLLOW = {30: 35, 40: 50, 60: 65, 65: 66, 70: 80, 80: 90,
          90: 100, 110: 120, 130: 140, 140: 150}
SNAP = {token: 400+18*i for i, token in enumerate(JOBS)}
ALWAYS = w(0x4fe8)


def networks():
    rows = []

    def emit(name, body):
        rows.append((f"65.CAB{len(rows)+1:03d} | {name}", body))

    def eq(mode, reg, value):
        return cmp(mode, "=", r(reg), value)

    def write(gate, name, values):
        # A scan-local cached gate is kept stable across all outputs.
        emit(name+"_GATE", gate+bit("OUT", 1805))
        for dst, src, immediate in values:
            emit(name, bit("ORG", 1805)+mov(r(dst), src if immediate else r(src), immediate))

    boot = bit("ORG", 1924)
    for reg in [*range(3500, 3530), *range(3540, 3547), *range(3560, 3565),
                *range(3590, 3596), 3772, 3773, 2840, 3642, 3648, 3780,
                3120, 3125, *range(3616, 3620), *range(2510, 2514)]:
        emit("BOOT_CLEAR", boot+mov(r(reg), 0))
    for reg in SNAP.values():
        emit("BOOT_INVALIDATE_SNAPSHOT", boot+mov(r(reg), 0))
    for reg, value in [(3839, MARKER), (3505, 1), (2554, 32), (2329, 27110),
                       (3610, 27428), (2509, 27401), (3642, 0), (3780, 0)]:
        emit("BENCH_IDENTITY", ALWAYS+mov(r(reg), value))
    emit("CLOCK_TIMER", contact("ORGN", 123, "T")+timer(123, 10))
    emit("CLOCK", contact("ORG", 123, "T")+add(r(2840), r(2840), r(3505)))
    for reg in (3611, 2508):
        emit("CLOCK_VIEW", ALWAYS+mov(r(reg), r(2840), False))
    emit("STAGE_SNAPSHOT", ALWAYS+mov(r(3507), r(3500), False))
    emit("CANDIDATE_CLEAR", ALWAYS+mov(r(3519), 0))
    emit("STATUS_AGE", ALWAYS+w(0x7fe8, 0xf464, r(2840), r(3518), r(3525)))
    emit("SOURCE_AGE", ALWAYS+w(0x7fe8, 0xf464, r(2840), r(3563), r(3526)))
    emit("REQUEST_SOURCE", eq("ORG", 3507, 0)+mov(r(3519), r(3772), False))
    # Release EN for a full scan before a subsequent asynchronous transaction.
    for token, following in FOLLOW.items():
        emit("CHAIN_NEXT", eq("ORG", 3507, 30)+eq("AND", 3501, token)+mov(r(3506), following))
    emit("CHAIN_DELAY", eq("ORG", 3507, 30)+cmp("AND", ">", r(3506), 0)+mov(r(3500), 40))
    emit("JOB_TERMINAL", eq("ORG", 3507, 30)+eq("AND", 3506, 0)+mov(r(3500), 0))
    emit("CHAIN_CLOCK", eq("ORG", 3500, 40)+timer(124, 20))
    write(eq("ORG", 3507, 40)+contact("AND", 124, "T"), "CHAIN_READY",
          [(3519, 3506, False), (3500, 0, True)])
    # Keep native ladder rows below the vendor's sixteen-row graph limit.
    tokens = list(JOBS)
    for start in range(0, len(tokens), 10):
        group = tokens[start:start+10]
        valid = eq("ORG", 3519, group[0])
        for token in group[1:]:
            valid += eq("OR", 3519, token)
        emit("WHITELIST", valid+bit("OUT" if start == 0 else "SET", 1803))
    # The authorized Err09 experiment also permits its already active code9.
    # Other active faults remain denied; the drive protection is unchanged.
    emit("EXPECTED_BENCH_FAULT", eq("ORG", 3541, 0)+eq("OR", 3541, 9)+bit("OUT", 1804))
    run_parts = [
        bit("ORG", 1804)+eq("AND", 3514, 1)+eq("AND", 3564, 1)+eq("AND", 3515, 1),
        bit("ORG", 1804)+eq("AND", 3560, 2)+eq("AND", 3540, 3)
        +eq("AND", 3543, 0),
        bit("ORG", 1804)+cmp("AND", ">", r(3525), -1)
        +cmp("AND", "<", r(3525), 16)+cmp("AND", ">", r(3526), -1)
        +cmp("AND", "<", r(3526), 61),
    ]
    for part in run_parts:
        emit("RUN_PERMIT", part+bit("OUT", 1804))
    emit("DENY_RUN", eq("ORG", 3519, 70)+bit("ANDN", 1804)+bit("RST", 1803))
    stopped = (eq("ORG", 3515, 1)+eq("AND", 3540, 3)+eq("AND", 3543, 0)
               +cmp("AND", ">", r(3525), -1)+cmp("AND", "<", r(3525), 16))
    emit("FRESH_STOPPED", stopped+bit("OUT", 1804))
    for token in (40, 110):
        emit("DENY_RESET", eq("ORG", 3519, token)+eq("AND", 3517, 0)+bit("RST", 1803))
        emit("DENY_RESET_STALE", eq("ORG", 3519, token)+bit("ANDN", 1804)+bit("RST", 1803))
    for token in (60, 130):
        emit("DENY_SOURCE_WITHOUT_SNAPSHOT", eq("ORG", 3519, token)+eq("AND", 3514, 0)+bit("RST", 1803))
        emit("DENY_SOURCE_NOT_STOPPED", eq("ORG", 3519, token)+bit("ANDN", 1804)+bit("RST", 1803))
    incoming = (eq("ORG", 3500, 0)+cmp("AND", ">", r(3519), r(3502), False)
                +bit("AND", 1803)+bit("ANDN", 1924))
    emit("ACCEPT_GATE", incoming+bit("OUT", 1803))
    # At most one fixed operation can match the single immutable candidate.
    for token, (operation, count, local, remote, value) in JOBS.items():
        gate = bit("ORG", 1803)+eq("AND", 3519, token)
        table = [0xa550, 0x0701, 1, operation, count, 12, local, 4, remote, 0]
        values = [(3580+i, v, True) for i, v in enumerate(table)]
        values += [(3509, operation, True), (3513, int(local == 3540), True)]
        if value == "restore":
            values.append((3570, 3561, False))
        elif value is not None:
            values.append((3570, value, True))
        if operation == 1 and local == 3560:
            values.append((3564, 0, True))
        write(gate, "FIXED_TABLE_"+str(token), values)
    for token in (30, 90):
        emit("STOP_ACK_CLEAR", bit("ORG", 1803)+eq("AND", 3519, token)+mov(r(3524), 0))
    write(bit("ORG", 1803)+eq("AND", 3519, 70), "RUN_INVALIDATES_STOP",
          [(3517, 0, True), (3524, 0, True)])
    write(bit("ORG", 1803), "ACCEPT", [(3501, 3519, False), (3502, 3519, False),
          (3506, 0, True), (3512, 0, True), (3500, 20, True)])
    emit("COUNT_REQUEST", bit("ORG", 1803)+add(r(3504), r(3504), r(3505)))
    emit("CONSUME_REQUEST", ALWAYS+mov(r(3772), 0))
    # Capture outputs from the previous call before invoking the worker again.
    emit("DONE_OR_ERROR", bit("ORG", 1802)+bit("OR", 1801)+bit("OUT", 1803))
    done = eq("ORG", 3507, 20)+bit("AND", 1803)
    emit("DONE_GATE", done+bit("OUT", 1803))
    good = (bit("ORG", 1803)+bit("ANDN", 1801)+eq("AND", 3590, 0))
    emit("GOOD_READ", good+eq("AND", 3509, 1)+eq("AND", 3591, 0x0103)+bit("OUT", 1804))
    emit("GOOD_WRITE", good+eq("AND", 3509, 3)+eq("AND", 3591, 0x0106)+bit("SET", 1804))
    emit("JOB_GOOD", bit("ORG", 1804)+mov(r(3512), 1))
    write(bit("ORG", 1803), "FINISH", [(3510, 3590, False), (3511, 3591, False), (3500, 30, True)])
    emit("COUNT_COMPLETION", bit("ORG", 1803)+add(r(3503), r(3503), r(3505)))
    for token, (operation, count, local, remote, value) in JOBS.items():
        gate = bit("ORG", 1803)+eq("AND", 3501, token)
        base = SNAP[token]
        fields = [(base, token, True), (base+1, 3590, False), (base+2, 3591, False),
                  (base+10, operation, True), (base+11, count, True),
                  (base+12, remote, True), (base+13, 1, True),
                  (base+14, 3570, False), (base+15, 3512, False),
                  (base+16, 2840, False), (base+17, 3503, False)]
        if operation == 1:
            fields += [(base+3+i, local+i, False) for i in range(count)]
        write(gate, "CAPTURE_"+str(token), fields)
    # Only freshly received status contributes to live telemetry/stop proof.
    emit("STATUS_BAD", bit("ORG", 1803)+eq("AND", 3513, 1)+mov(r(3515), 0))
    live = bit("ORG", 1804)+eq("AND", 3513, 1)
    write(live, "STATUS_GOOD", [(3515, 1, True), (3518, 2840, False),
          (3612, 3541, False), (3620, 2840, False), (2504, 3546, False)])
    for i in range(7):
        emit("REAL_STATUS_WORD", live+mov(r(2800+i), r(3540+i), False))
    emit("REAL_SAMPLE_SEQUENCE", live+add(r(3624), r(3624), r(3505)))
    source = bit("ORG", 1804)+eq("AND", 3513, 0)+eq("AND", 3509, 1)
    emit("SAVE_ORIGINAL_SOURCE", source+eq("AND", 3514, 0)+mov(r(3561), r(3560), False))
    write(source, "SOURCE_GOOD", [(3514, 1, True), (3564, 1, True), (3563, 2840, False)])
    for token in (30, 90):
        emit("STOP_ACK", bit("ORG", 1804)+eq("AND", 3501, token)+mov(r(3524), 1))
    emit("STOP_PROVEN", live+eq("AND", 3524, 1)+eq("AND", 3540, 3)
         +eq("AND", 3543, 0)+mov(r(3517), 1))
    for dest in (3616, 2510):
        emit("QUALITY_UNKNOWN", ALWAYS+mov(r(dest), 0))
        emit("QUALITY_GOOD", eq("ORG", 3515, 1)+cmp("AND", ">", r(3525), -1)
             +cmp("AND", "<", r(3525), 16)+mov(r(dest), 1))
    emit("RUN_MASK_ZERO", ALWAYS+mov(r(2306), 0))
    emit("RUN_MASK_FORWARD", eq("ORG", 3616, 1)+eq("AND", 2800, 1)+mov(r(2306), 1))
    emit("RUN_MASK_REVERSE", eq("ORG", 3616, 1)+eq("AND", 2800, 2)+mov(r(2306), 1))
    emit("JOB_TIMEOUT", eq("ORG", 3500, 20)+timer(125, 50))
    call = (eq("ORG", 3500, 20)+bit("AND", 1936)+w(0x7fe8)
            +contact("LD", 125, "T")+w(0xf31b, r(3580), r(3590)))
    for flag, relay in zip((0x6ffc, 0x6ffd, 0x6ffe), (1800, 1801, 1802)):
        call += w(flag)+bit("OUT", relay)
    emit("SINGLE_PORT3_WORKER", call)
    return rows


def validate(code):
    words = list(struct.unpack(">"+"H"*(len(code)//2), code))
    pos = 0
    while pos < len(words):
        op = words[pos]
        if op in (0xf47f, 0xf67f, 0xf462, 0xf464):
            size = 4
            if op in (0xf462, 0xf464):
                assert words[pos+3] in {r(n) for n in range(3840)}
        elif op in (0xf4ac, 0xf5ac):
            size = 3
            assert words[pos+2] in {r(n) for n in range(3840)}, "No D/system word write"
        elif op == 0xfd81:
            size = 3
            assert words[pos+2] in {0x390+2*n for n in (123, 124, 125)}
        elif op == 0xf31b:
            size = 3
            assert words[pos+1:pos+3] == [r(3580), r(3590)]
        elif op in (0x6ffc, 0x6ffd, 0x6ffe, 0x7fe8, 0xc400, 0x6400):
            size = 1
        elif op >> 12 in (0, 1, 12):
            size = 1
            assert 0x810+1800 <= (op & 4095) <= 0x810+1805, "No hardware output"
        elif op >> 12 in range(4, 12):
            size = 1
        else:
            raise ValueError(f"Unreviewed instruction {op:04x}")
        pos += size
    assert pos == len(words)


def build(raw):
    assert hashlib.sha256(raw).hexdigest() == SOURCE
    rows = networks()
    assert sum(body.count(w(0xf31b)) for _, body in rows) == 1
    return assemble_receiver(raw, rows, validate)

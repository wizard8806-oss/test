"""Coalesce only the thirteen first-scan rungs of the private Guard copies.

All moves remain separate and in order. No bus instruction runs here. The
result is an in-memory lab image, never a candidate for a device download.
"""
from hashlib import sha256
from pathlib import Path

from audit_oshsky_r1m import indexed, short, u16
from build_cascade_r10 import bit, mov, r
from build_oshsky_cascade_r3 import assemble, network_inventory
from build_oshsky_without_cl50 import remove_reviewed_networks
from check_oshsky_stand_joint import JointPoll
from prepare_oshsky_stand_joint import compact_plan
from validate_oshsky_stop4_capture import TableCPU


# Guard FULL, SIM with a stable slot, SIM with an intentionally changing slot.
SOURCES = {
    "b564ac9c2646aca055bd5c57293d2e424128f92b6e387d75251396e897110460",
    "2112e40e6015bf79203806057a2e79408776f8717516ebf15531ad90018c514e",
    "e1da05108c449ada501e3763dc067d9bd46a1675f2c426f5e1f12d93c28f6b5a",
}
FIRST = bit("ORG", 1924)
NAMES = ("65.CNF001", "65.CNF008")


def original():
    return [
        ("65.CNF001", FIRST + mov(r(3650), 0xa550)),
        ("65.CNF002", FIRST + mov(r(3651), 0x070a)),
        *((short(name), code) for name, code in compact_plan()),
        ("65.CNF021", FIRST + mov(r(3630), 0)),
        ("65.CNF022", FIRST + mov(r(3631), 65535)),
    ]


def grouped():
    rows = original()
    assert len(rows) == 13 and all(code.startswith(FIRST) for _, code in rows)
    # The vendor converter round-trips two groups of 23 and 27
    # words. A single run of all thirteen operations exceeds its limit.
    return {part[0][0]: FIRST + b"".join(code[2:] for _, code in part)
            for part in (rows[:6], rows[6:])}


def startup(codes):
    return [(name, code) for name, code in codes.items() if "65.CNF001" <= name <= "65.CNF022"]


class CompactPoll(JointPoll):
    """The same synthetic poll harness with the two saved boot networks."""
    def boot(self):
        rows = startup(self.net)
        assert rows == list(grouped().items())
        self.bits["M", 1924] = True
        for _, code in rows:
            self.execute(code)
        self.bits["M", 1924] = False
        self.execute(self.net["65.C001N006"])


class Trace(TableCPU):
    def __init__(self):
        super().__init__()
        self.writes = []
        # Unique input words reveal permutations and the inclusive BT_M tail.
        for i in range(127):
            self.regs["R", 5002+i] = 20000+i
        for i in range(3630, 3781):
            self.regs["R", i] = 40000+i

    def put(self, operand, value):
        self.writes.append((self.reg(operand), value))
        super().put(operand, value)


def verify(base: bytes, result: bytes):
    """Check saved instructions, sentinel write order and post-boot scheduling."""
    if not __debug__:
        raise RuntimeError("Assertions required")
    before, old = indexed(base)
    after, new = indexed(result)
    left, right = startup(old), startup(new)
    assert left == original() and right == list(grouped().items())
    index = list(old).index(NAMES[0])
    rows = list(old.items())
    assert rows[index:index+13] == left
    assert list(new.items()) == rows[:index] + right + rows[index+13:]
    assert before["payload"] == after["payload"] and before["key"] == after["key"]
    assert u16(before["image"], 262) - u16(after["image"], 262) == 11
    assert u16(after["image"], 264) - u16(before["image"], 264) == 11

    a, b = Trace(), Trace()
    for first in (False, True, False, True):
        for cpu, program in ((a, left), (b, right)):
            cpu.writes.clear()
            cpu.bits["M", 1924] = first
            for _, code in program:
                cpu.execute(code)
        assert a.writes == b.writes and a.regs == b.regs
        assert len(a.writes) == (139 if first else 0)
        if first:
            assert a.regs["R", 3778] == 20000 + 16*7
        assert a.regs["R", 3779] == 43779
    assert not a.transmissions and not b.transmissions

    prior, current = JointPoll(base), CompactPoll(result)
    assert prior.rows == current.rows and prior.regs == current.regs
    for mask in range(16):
        for poll in (prior, current):
            poll.boot()
            for i in range(4):
                poll.bits["M", 1748+i] = bool(mask & (1 << i))
        for _ in range(10):
            for slot in (0, 1, 1, 2, 3, 4, 5, 6, 7, 8, 9):
                prior.select(slot)
                current.select(slot)
                assert prior.active() == current.active()
                assert prior.bits == current.bits and prior.regs == current.regs
    assert not prior.transmissions and not current.transmissions


def compact(base: bytes, dll: Path) -> bytes:
    from check_fatek_network_graph import GraphChecker
    if not __debug__ or sha256(base).hexdigest() not in SOURCES:
        raise ValueError("Expected an unchanged Guard lab copy and enabled assertions")
    _, codes = indexed(base)
    rows = startup(codes)
    assert rows == original()
    edits = grouped()
    assert tuple(edits) == NAMES
    graph = GraphChecker(dll)
    for code in edits.values():
        assert graph.require(code)["canonicalHex"] == code.hex()
    removed = {name: code for name, code in rows if name not in edits}
    reduced, _ = remove_reviewed_networks(base, removed)
    result, added, _, _ = assemble(reduced, *network_inventory(reduced), edits, {})
    assert not added
    verify(base, result)
    return result

"""Offline comparison of the V4 pressure lab maps, using only synthetic FC03 replies.

The projected groups are NOT a capture from MasterOPC. No socket, OPC connection,
profile generation or write paths. Values and differences use hundredths of a bar.
"""
from argparse import ArgumentParser
import csv
from dataclasses import dataclass
import hashlib
from pathlib import Path
import struct
import sys

if sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from oshsky_modbus_readonly import FRESHNESS_SECONDS, ProtocolError, crc16, fc03
from prepare_oshsky_pair_opc import BINDINGS, BINDINGS_SHA, VERSION_TAGS


# PDU offsets. Preserve the known V4 boundary at 2206, even though a generic
# register combiner can fit this pair into a single block of 28 words.
FIRST = {
    "Pressure1_x100": 120, "Pressure1Hi": 121, "Pressure2_x100": 122, "Pressure2Hi": 123,
    "PressureBreakMask": 2330, "PressureMapGuard": 3968,
    "Vfd2FeedbackRaw": 6205, "Vfd1AI2Raw": 6212, "Vfd1FeedbackRaw": 6215, "Vfd2AI2Raw": 6216,
}
R2 = {**FIRST, "PressureSourceLocal": 130, "PressureSelectedLocal_x100": 132}
REQUIRED = set(R2.values()) | {2302, 2303, 2308, 2329, 2510, 2511, 2554, 2840}


def blocks(extra):
    """Keep the 18 observed groups and project extensions by register family."""
    data = BINDINGS.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != BINDINGS_SHA:
        raise ValueError("Unknown bindings")
    groups = {}
    for row in csv.DictReader(data.decode("utf-8-sig").splitlines()):
        start = int(row["pdu"])
        groups.setdefault(int(row["base_order"]), []).extend(range(start, start + int(row["words"])))
    groups[9].extend(VERSION_TAGS.values())
    if extra not in ({}, FIRST, R2):
        raise ValueError("Unknown pressure profile")
    if extra:
        groups[0] = [addr for addr in extra.values() if 120 <= addr <= 132]
        groups[7].append(extra["PressureBreakMask"])
        groups[19] = [extra["PressureMapGuard"]]
        groups[20] = [addr for addr in extra.values() if 6205 <= addr <= 6216]
    return tuple((min(g), max(g) - min(g) + 1) for _, g in sorted(groups.items()))


def frame(payload):
    return payload + struct.pack("<H", crc16(payload))


class MemoryRTU:
    """One artificial bus. The client under test assembles fragmented responses."""
    def __init__(self, words, *, late=None):
        self.words = words
        self.late = late
        self.requests = []
        self.pending = b""

    def settimeout(self, seconds):
        if seconds <= 0:
            raise TimeoutError

    def sendall(self, request):
        if self.pending or frame(request[:6]) != request or request[:2] != b"\x01\x03":
            raise ProtocolError("Expected a single valid FC03")
        start, count = struct.unpack(">HH", request[2:6])
        self.requests.append((start, count))
        if self.late is not None:
            self.pending, self.late = self.late, None
            return
        values = [self.words.get(i, 0) for i in range(start, start + count)]
        self.pending = frame(struct.pack(f">BBB{count}H", 1, 3, count * 2, *values))

    def recv(self, n):
        n = min(n, 2)
        result, self.pending = self.pending[:n], self.pending[n:]
        return result


def scan(bus, plan):
    """Never merge data from an incomplete scan with the next one."""
    current = {}
    for start, count in plan:
        values = fc03(bus, "rtu-over-tcp", 1, start, count)
        current.update(enumerate(values, start))
    return current


@dataclass(frozen=True)
class Pair:
    first: int | None
    second: int | None
    status: str

    @property
    def difference(self):
        if self.status == "consistent" and None not in (self.first, self.second):
            return self.second - self.first
        return None


def evaluate(words, *, previous, age, interval):
    """Conservative model only. Age is the oldest required reply in this cycle.

    'previous' is the preceding complete scan's clock, or None on startup/link loss.
    A change between pressure, exported and AI2 groups can be a real transition.
    Frequency quality is an additional check, never evidence of fresh U0-18.
    """
    if not REQUIRED <= words.keys():
        return Pair(None, None, "incomplete")
    if words[2329] != 27110 or words[2554] != 32 or words[3968] == 0xA55A:
        return Pair(None, None, "map")
    if (previous is None or not 0 <= age <= FRESHNESS_SECONDS or not 0 < interval <= FRESHNESS_SECONDS
            or not 0 < (words[2840] - previous) % 65536 <= FRESHNESS_SECONDS + 1):
        return Pair(None, None, "freshness")

    values = []
    changed = False
    for bit, base, ai in ((0, 120, 6212), (1, 122, 6216)):
        valid = (words[base + 1] == 0 and 0 <= words[base] <= 1600 and 200 <= words[ai] <= 1000
                 and not words[2330] & (1 << bit) and words[2510 + bit] in (1, 2))
        values.append(words[base] if valid else None)
        if valid and words[base] != 2 * (words[ai] - 200):
            changed = True
    source = words[130]
    if source not in (1, 2) or words[2303] != 1:
        return Pair(*values, "no selected pair")
    if words[132] != words[120 if source == 1 else 122]:
        return Pair(*values, "inconsistent selection")
    if changed or (source, words[132]) != (words[2308], words[2302]):
        return Pair(*values, "different samples")
    return Pair(*values, "consistent" if None not in values else "channel unavailable")


def example(first=266, second=290, source=1, tick=7):
    """Artificial even hundredths, selected drive and pressure source independent."""
    selected = (first, second)[source - 1]
    return {120: first, 121: 0, 122: second, 123: 0, 130: source, 132: selected,
            2302: selected, 2303: 1, 2304: 2, 2308: source, 2329: 27110, 2330: 0,
            2510: 1, 2511: 2, 2554: 32, 2840: tick, 3968: 0,
            6205: 1731, 6212: 200 + first // 2, 6215: 1803, 6216: 200 + second // 2}


def check_selection(source):
    """Run only the selection and export rungs from a checked, saved r1q.

    Inputs R120 and R122 are already scaled. All transport, quality and
    clock fields outside this slice are synthetic.
    """
    from audit_oshsky_r1m import checked, indexed, short
    from prepare_oshsky_r1q import CANDIDATE
    from validate_oshsky_stop4_capture import CPU

    _, programs = indexed(checked(source, CANDIDATE))
    code = {short(k): v for k, v in programs.items()}
    order = ("65.31", "65.32", "65.13", "65.14", "65.15", "65.16", "65.17", "10.01",
             "95.087", "95.088", "95.089", "95.090", "95.091", "95.103")
    plan = blocks(R2)
    count = 0
    for source1 in (True, False):
        for raw2 in range(201, 1000):
            second = 2 * (raw2 - 200)
            cpu = CPU()
            cpu.set(M741=True, D270=2, M610=source1, M611=True, D212=337, D216=raw2,
                    M2008=True, M102=True, R120=274, R122=second)
            for name in order:
                cpu.execute(code[name])
            words = example(274, second)
            for addr in (120, 122, 130, 132, 2302, 2303, 2304, 2308):
                words[addr] = cpu.value(f"R{addr}")
            words[2510] = int(source1)
            received = scan(MemoryRTU(words), plan)
            local = received[130], received[132]
            exported = received[2308], received[2302]
            expected = (1, 274) if source1 else (2, second)
            if (local != expected or exported != expected or received[2304] != 2 or received[2303] != 1):
                raise ValueError("Unexpected pressure selection or leading drive")
            pair = evaluate(received, previous=0, age=6, interval=7)
            if pair.second != second or pair.difference != (second - 274 if source1 else None):
                raise ValueError("Unexpected channel comparison")
            count += 1
    return count


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--pdw", type=Path, help="Optional saved r1q copy, read only")
    args = parser.parse_args()
    if args.pdw:
        print("Saved r1q selection and simulated pressure comparisons", check_selection(args.pdw))
    for label, extra in (("V4", {}), ("+10", FIRST), ("R2", R2)):
        plan = blocks(extra)
        sizes = [5 + 2 * length for _, length in plan]
        print(label, "FC03", len(plan), "RTU bytes", sum(sizes) + 8 * len(plan), "replies", sizes)
    memory = MemoryRTU({})
    clock = None
    for t, p1, p2, selected in [(0, 268, 294, 1), (7, 266, 290, 1), (14, 264, 264, 2), (21, 262, 230, 2)]:
        memory.words = example(p1, p2, selected, t)
        current = scan(memory, blocks(R2))
        pair = evaluate(current, previous=clock, age=6, interval=7)
        clock = current[2840]
        print("model", t, pair, "P2-P1", pair.difference)

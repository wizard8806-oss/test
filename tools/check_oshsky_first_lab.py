"""Replay saved PLC recorder outputs through an isolated FC03 memory stream.

Usage: python -B tools/check_oshsky_first_lab.py saved-r1q.pdw (requires lupa.lua51)
The Lua API is simulated. This does not start MasterOPC or open any socket.
"""
from collections import Counter
from pathlib import Path
import struct
import sys

from lupa.lua51 import LuaRuntime

from audit_oshsky_r1m import checked
from build_oshsky_stop4_capture import FIELDS, SLOTS, network_inventory
from oshsky_modbus_readonly import ProtocolError, crc16, fc03
from prepare_oshsky_r1q import CANDIDATE
from validate_oshsky_stop4_capture import replay_recorders

SINGLE = {2554, 2329, 2840, 3203, *SLOTS.values()}
PAYLOADS = {(base + offset, count) for base in SLOTS.values()
            for offset, count in [(0, 28), (28, 28), (56, 20)]}
ALLOWED = {(reg, 1) for reg in SINGLE} | {(3200, 2)} | PAYLOADS


class Memory:
    """An RTU responder with fragmenting reads and one-shot disturbances."""
    def __init__(self, lua):
        self.values = {2554: 32, 2329: 27110, 2840: 100, 3200: 27426, 3201: 38109, 3203: 900}
        self.values.update(dict.fromkeys(SLOTS.values(), 0))
        self.counts = Counter()
        self.invalid = []
        self.lua = lua
        self.transform = lambda addr, size, frame: frame
        self.reply = b""

    def settimeout(self, timeout):
        pass

    def sendall(self, data):
        unit, fn, start, count, _ = struct.unpack(">BBHHH", data)
        if ((unit, fn) != (1, 3) or crc16(data) or (start, count) not in ALLOWED
                or self.reply):
            self.invalid.append((unit, fn, start, count))
            raise ValueError("Unexpected simulated request")
        self.counts[start, count] += 1
        payload = struct.pack(">" + "H" * count, *(self.values[start+i] for i in range(count)))
        packet = bytes([1, 3, 2*count]) + payload
        self.reply = self.transform(start, count, packet + struct.pack("<H", crc16(packet)))

    def recv(self, maximum):
        size = min(3, maximum)
        head, self.reply = self.reply[:size], self.reply[size:]
        return head

    def read(self, base, n, change, order):
        if (change, order) != (False, "10325476"):
            self.invalid.append(("byte order",))
            return True, None
        try:
            values = fc03(self, "rtu-over-tcp", 1, base, n)
        except ProtocolError:
            return True, None
        return False, self.lua.table_from(values)

    def tick(self):
        for k, v in ((2840, 7), (3203, 115)):
            self.values[k] = (self.values[k] + v) % 65536

    def load(self, data, base):
        self.values.update({base+i: x for i, x in enumerate(data)})


def verify(path):
    if not __debug__:
        raise ValueError("Run without -O")
    samples = {}
    cases = replay_recorders(network_inventory(checked(path, CANDIDATE))[2], [3, 7, 9], samples)
    data = {SLOTS[k]: [row[f] for f in FIELDS] for k, row in samples.items()}
    assert all(len(words) == 76 for words in data.values())
    assert [data[base][0] for base in SLOTS.values()] == [1, 2, 3, 0]
    lua = LuaRuntime(unpack_returned_tuples=True)
    factory = lua.execute(Path(__file__).with_name("oshsky_first_lab.lua").read_text("utf-8"))
    trials = []

    def setup():
        mem = Memory(lua)
        trials.append(mem)
        return mem, factory(mem.read)

    mem, observe = setup()
    mem.values[2840] = mem.values[3203] = 65534
    assert observe() == "baseline"
    mem.tick()
    state, changes, ids = observe()
    assert state == "verified" and not list(changes) and not any(ids.values())
    assert not (PAYLOADS & mem.counts.keys())
    for base, words in data.items():
        mem.load(words, base)
    mem.tick()
    state, changes, ids = observe()
    assert state == "verified" and len(list(changes)) == 3
    for base in changes:
        saved = changes[base]
        assert [saved.words[i] for i in range(1, 77)] == data[base]
        assert not saved.occupied_at_start
    mem.tick()
    assert not list(observe()[1])
    assert sum(mem.counts[x] for x in PAYLOADS) == 9
    # Exercise the fourth slot independently. This artificial pattern checks
    # position and width only, not the meaning of an actual PLC mode fault.
    pattern = [4] + [65535 - i for i in range(75)]
    mem.load(pattern, 3480)
    mem.tick()
    state, changes, _ = observe()
    assert state == "verified" and list(changes) == [3480]
    assert [changes[3480].words[i] for i in range(1, 77)] == pattern
    mem.tick()
    assert not list(observe()[1])
    assert all(mem.counts[x] == 1 for x in PAYLOADS)
    # A fresh recorder can reuse a sequence number after an interruption.
    # Do not confuse its payload with an accepted snapshot from before the gap.
    mem, observe = setup()
    mem.load(data[3240], 3240)
    assert observe() == "baseline"
    mem.tick()
    assert observe()[1][3240].occupied_at_start
    mem.tick()
    mem.values[3200] = 0
    assert observe() == "unknown"
    mem.values[3200] = 27426
    revised = data[3240].copy()
    revised[3] = (revised[3] + 123) % 65536
    mem.load(revised, 3240)
    mem.tick()
    assert observe() == "baseline"
    mem.tick()
    state, changes, _ = observe()
    assert state == "verified" and list(changes) == [3240]
    assert changes[3240].occupied_at_start and changes[3240].words[4] == revised[3]
    mem.tick()
    assert not list(observe()[1])
    for corrupt in ("short", "crc", "single", "changed", "inside", "final", "wrong_tag"):
        mem, observe = setup()
        mem.load(data[3240], 3240)
        assert observe() == "baseline"
        mem.tick()

        def fault(addr, n, packet):
            if addr == 3268:
                if corrupt == "short":
                    return packet[:-1]
                if corrupt == "crc":
                    return packet[:-1] + bytes([packet[-1] ^ 1])
                if corrupt == "single":
                    return packet[:1]
                if corrupt == "changed":
                    mem.values[3240] = 2
                if corrupt == "wrong_tag":
                    mem.values[3201] = 0
            if corrupt == "inside" and (addr, n) == (3240, 28):
                payload = packet[:3] + b"\x00\x05" + packet[5:-2]
                return payload + struct.pack("<H", crc16(payload))
            if corrupt == "final" and addr == 3240 and n == 1 and mem.counts[addr, n] == 3:
                mem.values[3320] = 7
            return packet

        mem.transform = fault
        assert observe() == "unknown", corrupt
        mem.transform = lambda a, n, p: p
        mem.values.update({3240: 1, 3320: 0, 3201: 38109})
        mem.tick()
        assert observe() == "baseline"
        mem.tick()
        state, changes, _ = observe()
        assert state == "verified" and changes[3240].occupied_at_start
        assert [changes[3240].words[i] for i in range(1, 77)] == data[3240]
    for reg in (3200, 3201, 2329, 2554, 2840, 3203):
        mem, observe = setup()
        mem.load(data[3240], 3240)
        assert observe() == "baseline"
        before = mem.values[reg]
        mem.tick()
        mem.values[reg] = before if reg in (2840, 3203) else 0
        assert observe() == "unknown"
        assert not (PAYLOADS & mem.counts.keys())
    assert all(not m.invalid for m in trials)
    print("PASS", len(cases), "PLC cases,", len(trials), "in-memory trials,",
          sum(sum(m.counts.values()) for m in trials), "FC03, three complete 76-word matches, no writes")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))

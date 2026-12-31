"""Independent offline model for Stand requests 649 and 1689 after startup.

Only the frame size is known. The data, window samples and TCP observations
are artificial. This test has no Windows API, socket or live polling path.
"""
import struct
import unittest
from dataclasses import dataclass, replace

from check_oshsky_pressure_pair import MemoryRTU, blocks, frame
from oshsky_modbus_readonly import ProtocolError, fc03


FIRST = blocks({})[0]
VALUES = [11, 22, 33, 44]
REPLY = frame(struct.pack(">BBB4H", 1, 3, 8, *VALUES))


@dataclass(frozen=True)
class Snapshot:
    clients: tuple = ("reader",)
    binding: str | None = "stand"
    session: int = 1
    foreground: str | None = "gateway"


START = Snapshot()


class Samples(MemoryRTU):
    """One-byte delivery. A check occurs after send and after each byte.

    The foreground can change once for the rest of the read. A separate
    violation, when present, is seen at only one sample. The final sample is
    healthy, so a guard looking only at the end would miss that violation.
    """
    def __init__(self, at, foreground, change, reply, strict):
        super().__init__({}, late=reply)
        self.at = at
        self.foreground = foreground
        self.change = change
        self.strict = strict
        self.consumed = 0
        self.stop = None

    def observe(self, *, final=False):
        snapshot = START
        if not final and self.consumed >= self.at:
            snapshot = replace(START, foreground=self.foreground)
            if self.consumed == self.at:
                snapshot = replace(snapshot, **self.change)
        if self.stop is not None:
            return
        if snapshot.clients != START.clients:
            self.stop = "other client"
        elif snapshot.binding != START.binding:
            self.stop = "lost binding"
        elif snapshot.session != START.session:
            self.stop = "new session"
        elif self.strict and snapshot.foreground != START.foreground:
            self.stop = "focus"

    def sendall(self, request):
        super().sendall(request)
        self.observe()

    def recv(self, n):
        data = super().recv(min(n, 1))
        self.consumed += len(data)
        self.observe()
        return data

    def read_group(self, group):
        # Finish parsing even if the observer saw a fault while receiving.
        # The release decision has to remember it after the window recovers.
        decoded = fc03(self, "rtu-over-tcp", 1, *group)
        self.observe(final=True)
        return decoded, self.stop, decoded if self.stop is None else None


def replay(at, foreground, *, strict=False, reply=REPLY, **change):
    return Samples(at, foreground, change, reply, strict).read_group(FIRST)


class InFlightTests(unittest.TestCase):
    def test_focus_alone_at_every_byte_boundary(self):
        self.assertEqual((len(REPLY), FIRST[1]), (13, 4))
        for offset in range(14):
            for foreground in ("gateway", "other", None):
                with self.subTest(offset=offset, foreground=foreground):
                    current = replay(offset, foreground, strict=True)
                    trial = replay(offset, foreground)
                    self.assertEqual(trial, (VALUES, None, VALUES))
                    if foreground == "gateway":
                        self.assertEqual(current, trial)
                    else:
                        self.assertEqual(current, (VALUES, "focus", None))

    def test_observed_violation_outlives_focus_transition(self):
        changes = [({"clients": ("reader", "extra")}, "other client"),
                   ({"binding": None}, "lost binding"),
                   ({"session": 2}, "new session")]
        for offset in range(14):
            for foreground in ("gateway", "other", None):
                for change, violation in changes:
                    with self.subTest(offset=offset, foreground=foreground, fault=violation):
                        self.assertEqual(replay(offset, foreground, **change),
                                         (VALUES, violation, None))

    def test_table_check_at_last_byte_of_reply_1689(self):
        # Gateway still owns the foreground. A table point can nevertheless
        # be unconfirmed, even if the subsequent observation is healthy.
        plan = blocks({})
        cycles, index = divmod(1689 - 1, len(plan))
        address, count = plan[index]
        self.assertEqual((cycles, index + 1, count), (93, 15, 6))
        values = [1, 2, 3, 4, 5, 6]
        packet = frame(struct.pack(">BBB6H", 1, 3, 12, *values))
        self.assertEqual(len(packet), 17)
        for binding, expected in (
            (START.binding, (values, None, values)),
            (None, (values, "lost binding", None)),
            ("other", (values, "lost binding", None)),
        ):
            with self.subTest(binding=binding):
                bus = Samples(len(packet), START.foreground, {"binding": binding},
                              packet, strict=True)
                self.assertEqual(bus.read_group(plan[index]), expected)
                self.assertEqual(bus.requests, [(address, count)])

        damaged = packet[:-1] + bytes([packet[-1] ^ 1])
        with self.assertRaisesRegex(ProtocolError, "CRC"):
            fc03(MemoryRTU({}, late=damaged), "rtu-over-tcp", 1, address, count)

    def test_same_shape_can_hide_a_different_source(self):
        # Identical address, function and size. The RTU reply does not encode
        # the name of the station. A valid CRC alone accepts either fixture.
        other = frame(struct.pack(">BBB4H", 1, 3, 8, 55, 66, 77, 88))
        decoded, _, released = replay(8, "other", reply=other)
        self.assertEqual(decoded, [55, 66, 77, 88])
        self.assertEqual(released, decoded)
        self.assertIsNone(replay(8, "other", reply=other, binding="different")[2])

    def test_focus_does_not_hide_bit_errors_or_short_reads(self):
        for foreground in ("gateway", "other", None):
            for bit in range(len(REPLY) * 8):
                broken = bytearray(REPLY)
                broken[bit // 8] ^= 1 << (bit % 8)
                with self.assertRaises(ProtocolError):
                    replay(0, foreground, reply=bytes(broken))
            for end in range(len(REPLY)):
                with self.assertRaises(ProtocolError):
                    replay(0, foreground, reply=REPLY[:end])

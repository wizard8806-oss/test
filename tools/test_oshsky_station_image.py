"""Full station reply tests in memory only."""
import unittest
from struct import Struct

from oshsky_gateway_lab.drain_trials import framed, request
from oshsky_gateway_lab.zero_stream import ReadStream

from oshsky_gateway_lab.snapshot import Banks
from oshsky_gateway_lab.station_image import (
    Anchor, PressureSamples, Rejected, SIZE, SOURCES, UNKNOWN, WORDS,
    image, inspect, order, parse, registers, wire,
)


def sample(t, *, boot=1, p=278, source_age=0, update=None):
    at = t & 65535
    r = dict.fromkeys(SOURCES, 0)
    r.update({2840: at, 2329: 27110, 2302: p, 2303: 1, 2306: 2, 2308: 1,
              2508: at, 2509: 27401, 2554: 32, 2551: 0x3f00, 3610: 27428, 3611: at})
    for i in range(4):
        running = i == 1
        r[2800 + i * 8] = 1 if running else 3
        r[2500 + i] = 371 if running else 0
        r[2510 + i] = 2 if running else 1
        r[3616 + i] = 1
        r[3620 + i] = at
        r[3624 + i] = t % 65535 + 1
    r.update(update or {})
    return image(r, version=(t * 2) & 65535, boot=boot, pressure_age=source_age)


def display(row, *, now=11):
    base = sample(10)
    return inspect(parse(wire(row)), base, Anchor(base, 10), now)


def compact(row, revision, pressure_age_ds):
    """29-word test fixture. Bit order and format number are lab choices.

    Pressure age precedes the trailing revision. Consume already checked
    example inputs only. This fixture does not generate a PLC program.
    """
    r = registers(row)
    pair = revision >> 16, revision & 65535
    flags = r[2303] | (r[2308] << 1) | (r[2306] << 3)
    flags |= sum(r[2510+i] << (7+2*i) for i in range(4))
    ages = [min(127, (r[3611]-r[3620+i]) & 65535) | (r[3616+i] << 7) for i in range(4)]
    words = (*pair, 29, row[2], r[2302], flags, r[2550], r[2551] & 255,
             *(r[2500+i] for i in range(4)), *(r[2800+8*i] for i in range(4)),
             *(r[3612+i] for i in range(4)), *(r[3624+i] for i in range(4)),
             ages[0] | ages[1] << 8, ages[2] | ages[3] << 8, pressure_age_ds, *pair)
    return framed(bytes((1, 3, 58)) + Struct(">29H").pack(*words))


# A different, incompatible format. Illustrative low-byte tag only.
AGE_LAYOUT = 0xa6


def compact28(row, revision, age_ds):
    """Encode at the source. No change to any existing 28-word reader."""
    if age_ds is not None and (type(age_ds) is not int or age_ds < 0):
        raise ValueError("invalid age")
    words = list(Struct(">29H").unpack(compact(row, revision, UNKNOWN)[3:-2]))
    del words[26]
    # The accumulator must saturate before narrowing, never wrap back to 0.
    words[2] = AGE_LAYOUT | ((255 if age_ds is None else min(254, age_ds)) << 8)
    return framed(bytes((1, 3, 56)) + Struct(">28H").pack(*words))


def unpack28(frame):
    stream = ReadStream()
    stream.request(request(61), 0)
    verified = stream.reply(frame, 1)
    if not verified or verified[1] != 3:
        raise Rejected("incomplete")
    words = Struct(">28H").unpack(verified[3:-2])
    if (words[2] & 255) != AGE_LAYOUT or words[:2] != words[-2:] or words[1] & 1:
        raise Rejected("format or commit")
    return words, words[2] >> 8


class StationImage(unittest.TestCase):
    def test_compact_packing(self):
        revisions = (0xfffe, 0x10000, 0xfffffffe, 0)
        for n in revisions:
            for channel in (1, 2):
                for mask in range(16):
                    for age in (0, 14, 15, UNKNOWN):
                        row = sample(11, source_age=age, update={
                            2306: mask, 2308: channel, 2550: 4096, 2551: 0xffff,
                            3613: 47, 3619: 0, 3622: (11-128) & 65535})
                        frame = compact(row, n, age)
                        stream = ReadStream()
                        stream.request(request(63), 0)
                        self.assertEqual(len(frame), 63)
                        data = Struct(">29H").unpack(stream.reply(frame, 1)[3:-2])
                        self.assertEqual(data[:2], data[-2:])
                        self.assertEqual(data[0] << 16 | data[1], n)
                        self.assertEqual(data[26], age)
                        flags = data[5]
                        self.assertEqual(((flags >> 1) & 3, (flags >> 3) & 15), (channel, mask))
                        self.assertEqual([(flags >> (7+2*i)) & 3 for i in range(4)], [1, 2, 1, 1])
                        self.assertEqual(data[6:8], (4096, 255))
                        self.assertEqual(data[8:12], (0, 371, 0, 0))
                        self.assertEqual(data[12:16], (3, 1, 3, 3))
                        self.assertEqual(data[16:20], (0, 47, 0, 0))
                        self.assertEqual(data[20:24], (12, 12, 12, 12))
                        self.assertEqual(data[24:26], (0x8080, 0x00ff))

    def test_compact_age_in_format_word(self):
        row = sample(11)
        full = Struct(">29H").unpack(compact(row, 22, UNKNOWN)[3:-2])
        for age in [*range(513), 65535, 65536, 65537, None]:
            words, decoded = unpack28(compact28(row, 22, age))
            self.assertEqual(words[:2] + words[3:], full[:2] + full[3:26] + full[27:])
            self.assertEqual(decoded, 255 if age is None else min(254, age))
            self.assertEqual(decoded < 30, age is not None and age < 30)
        # A valid old packet with the same length is still incompatible.
        old = list(full[:26] + full[27:])
        old[2] = 28
        with self.assertRaises(Rejected):
            unpack28(framed(bytes((1, 3, 56)) + Struct(">28H").pack(*old)))
        with self.assertRaises(Rejected):
            unpack28(compact(row, 22, 0))
        # No arrival time on the wire. Ten valid, increasing frames are
        # indistinguishable whether read immediately or a minute later.
        for t in range(11, 21):
            words, age = unpack28(compact28(sample(t), 2*t, 0))
            self.assertEqual((words[1], age), (2*t, 0))

    def test_all_wire_boundaries(self):
        row = sample(11)
        self.assertEqual((WORDS.size // 2, SIZE), (55, 115))
        for prefix in (b"", b"\0"):
            frame = prefix + wire(row)
            for i in range(1, len(frame)):
                self.assertEqual(parse(frame[:i], frame[i:]), row)
            self.assertEqual(parse(*(bytes([b]) for b in frame)), row)

    def test_bad_frame_or_map(self):
        row = sample(11)
        frame = wire(row)
        for bad in (frame[:-1], frame + b"x", frame[:-1] + bytes([frame[-1] ^ 1]),
                    wire((23,) + row[1:-1] + (23,)), wire(row[:-1] + (24,)),
                    wire(sample(11, update={2329: 0})), wire(sample(11, update={2554: 0}))):
            with self.assertRaises(Rejected):
                parse(bad)

    def test_equal_values_loss_duplicate_reboot_and_wrap(self):
        for t in (1, 32767, 65535):
            self.assertEqual(order(sample(t+1), sample(t)), "advanced")
            self.assertEqual(Anchor(sample(t), t).age(sample(t+1), t+1), 0)
        self.assertEqual(order(sample(14), sample(10)), "advanced")
        self.assertEqual(order(sample(9), sample(10)), "old or ambiguous")
        self.assertEqual(order(sample(10), sample(10)), "duplicate")
        self.assertEqual(order(sample(10, p=0), sample(10)), "conflict")
        self.assertEqual(order(sample(11, boot=2), sample(10)), "boot changed")
        self.assertEqual(order(sample(10), None), "no reference")
        self.assertEqual(order(sample(16384), sample(0)), "old or ambiguous")
        for row in (sample(10), sample(9), sample(10, p=0), sample(11, boot=2)):
            with self.assertRaises(Rejected):
                display(row)
        with self.assertRaises(Rejected):
            display(sample(11), now=10)
        with self.assertRaises(Rejected):
            display(sample(11), now=10+16384)
        with self.assertRaises(Rejected):
            inspect(sample(11), sample(10), None, 11)

    def test_full_reuse_is_indistinguishable(self):
        # If boot, ticks and counters can repeat, the same bytes reappear.
        a = sample(11, update={3624+i: 12 for i in range(4)})
        b = sample(65536+11, update={3624+i: 12 for i in range(4)})
        self.assertEqual(wire(a), wire(b))

    def test_delayed_but_growing(self):
        previous = sample(10)
        anchor = Anchor(previous, 10)
        for t in (11, 12, 13):
            row = parse(wire(sample(t, p=278)))
            self.assertEqual(order(row, previous), "advanced")
            self.assertEqual(inspect(row, previous, anchor, t).pressure_cbar, 278)
            with self.assertRaisesRegex(Rejected, "late"):
                inspect(row, previous, anchor, t+60)
            # A stale request could also deliver this same image one second late.
            self.assertEqual(inspect(row, previous, anchor, t+1).pressure_cbar, 278)
            previous = row
        self.assertEqual(display(sample(11), now=25).pressure_cbar, 278)
        with self.assertRaisesRegex(Rejected, "late"):
            display(sample(11), now=26)

    def test_gate_each_signal(self):
        self.assertEqual(display(sample(11)).hz_tenths, (0, 371, 0, 0))
        lost = display(sample(11, update={2511: 0, 2550: 4096, 3616+3: 0}))
        self.assertEqual(lost.hz_tenths, (0, None, 0, None))
        self.assertEqual(lost.faults, (0, 0, 0, None))
        self.assertEqual(lost.native, (3, 1, 3, None))
        self.assertEqual((lost.run_mask, lost.alarms), (2, 4096))
        self.assertEqual(display(sample(11, update={2551: 0x3f01})).alarms, 65536)
        self.assertIsNone(display(sample(11, update={2306: 16})).run_mask)
        for bad in ({2501: 5991}, {2501: 0}, {2511: 1}, {2509: 0}, {2508: 7}):
            self.assertIsNone(display(sample(11, update=bad)).hz_tenths[1])
        for i in range(4):
            for bad in ({3620+i: 6}, {3624+i: 11}, {3616+i: 0}, {3610: 0}, {3611: 10}):
                value = display(sample(11, update=bad))
                self.assertIsNone(value.faults[i])
                self.assertIsNone(value.hz_tenths[i])
                self.assertEqual(value.pressure_cbar, 278)
        for bad in ({2303: 0}, {2308: 3}, {2302: 1601}):
            self.assertIsNone(display(sample(11, update=bad)).pressure_cbar)
        self.assertIsNone(display(sample(11, source_age=14), now=12).pressure_cbar)
        self.assertIsNone(display(sample(11, source_age=UNKNOWN)).pressure_cbar)

    def test_pressure_samples(self):
        s = PressureSamples()

        def step(t, ch, event=None, p=280, shown=280):
            return s.update(t, channel=ch, selected=p, available=True,
                            display=(shown, 1, ch), completion=event)
        self.assertEqual(step(0, 1), UNKNOWN)
        self.assertEqual(step(1, 1, (1, 280)), 0)
        self.assertEqual(step(2, 1, (2, 280)), 1)
        self.assertEqual(step(3, 1, (1, 280)), 0)
        self.assertEqual(step(4, 2), UNKNOWN)
        self.assertEqual(step(5, 2, (1, 280)), UNKNOWN)
        self.assertEqual(step(6, 2, (2, 280)), 0)
        self.assertEqual(step(7, 2, (2, None)), UNKNOWN)
        self.assertEqual(step(8, 2), UNKNOWN)
        self.assertEqual(step(9, 2, (2, 340), p=340), UNKNOWN)
        self.assertEqual(step(10, 2, p=340, shown=340), 1)
        self.assertEqual(step(70000, 2, p=340, shown=340), UNKNOWN)

    def test_pinning_and_misordered_capture(self):
        old, new, again = (sample(t, p=260+t) for t in (10, 11, 12))
        width = len(old)
        for cut in range(width+1):
            bank = Banks(3, old)
            token = bank.begin()
            row = bank.data[token[1]][:cut]
            self.assertTrue(bank.publish(new))
            self.assertTrue(bank.publish(again))
            row += bank.data[token[1]][cut:]
            bank.finish(token)
            self.assertEqual(parse(wire(row)), old)
            if 0 < cut < width:
                with self.assertRaises(Rejected):
                    parse(wire(old[:cut] + new[cut:]))
        # Negative control. Reading both edge words first defeats their check.
        mixed = old[:1] + new[1:-1] + old[-1:]
        self.assertEqual(parse(wire(mixed)), mixed)
        self.assertNotIn(mixed, (old, new))


if __name__ == "__main__":
    unittest.main()

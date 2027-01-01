"""Synthetic Port 4 fixtures and replay of the isolated SoftFBs status page."""
import csv
import unittest
from dataclasses import replace
from pathlib import Path
from struct import pack

from oshsky_gateway_lab import stand_joint
from oshsky_gateway_lab.drain_trials import framed
from oshsky_gateway_lab.stand_guard import READS, receive, synthetic
from oshsky_gateway_lab.station_rtc import millis
from oshsky_gateway_lab.zero_stream import ReadStream, Rejected, crc16, valid_crc
from test_oshsky_stand_joint import BIN, CLOCK, words


def stable(t, **kwargs):
    body = words(t, **kwargs)
    return synthetic(body[0], body, body[0], body[0], start=t*1000, finish=t*1000+500)


def read(capture, previous=stable(0), now=1500, clock=CLOCK):
    return receive(capture, previous, convention=BIN, trust=clock, now=now)


class Port4(unittest.TestCase):
    def test_complete_ordered_fc03(self):
        capture = stable(1)
        stream = ReadStream()
        frames = (capture.before, capture.body, capture.after)
        self.assertEqual(tuple(map(len, frames)), (7, 161, 9))
        for i, ((offset, count), frame) in enumerate(zip(READS, frames, strict=True)):
            request = framed(pack(">BBHH", 1, 3, offset, count))
            at = i*150+1000
            self.assertIsNone(stream.request(request[:4], at))
            self.assertEqual(stream.request(request[4:], at+1), request)
            for byte in frame[:-1]:
                self.assertIsNone(stream.reply(bytes([byte]), at+100))
            self.assertEqual(stream.reply(frame[-1:], at+120), frame)
        self.assertEqual(read(capture).hz_tenths, (0, 373, 5990, 0))

    def test_every_split_and_inside_publication(self):
        old, new = words(1), words(2)
        for i in range(1, 78):
            # Sequential FC03 with one instantaneous change during the read.
            mixed = old[:i]+new[i:]
            crossing = synthetic(1, mixed, 2, 2, start=900, finish=1450)
            self.assertTrue(valid_crc(crossing.body))
            with self.assertRaises(Rejected):
                crossing.checked(BIN)
            if mixed != old and mixed != new:
                with self.assertRaises(Rejected):
                    stand_joint.decode(crossing.body, convention=BIN)
        # A stalled writer, including before the first and after the last
        # body word. Do not accept even if the body looks fully coherent.
        for i in range(79):
            for body in (new[:i]+old[i:], old[:78-i]+new[78-i:]):
                with self.assertRaises(Rejected):
                    synthetic(1, body, 1, 2, start=900, finish=1450).checked(BIN)

    def test_all_interior_spans(self):
        # Both boundary triples read first. Use a distinctive sentinel at
        # each interior location to count changed spans, not valid readings.
        old = words(1)
        other = [v ^ 0x100 for v in old]
        checksum = crc16(stand_joint.WORDS.pack(*old))
        changed = detected = 0
        for left in range(3, 75):
            for right in range(left+1, 76):
                mixed = old[:left]+other[left:right]+old[right:]
                crossing = synthetic(1, mixed, 2, 2, start=1000, finish=1500)
                self.assertEqual(mixed[:3], mixed[-3:])
                self.assertTrue(valid_crc(crossing.body))
                changed += 1
                detected += checksum != crc16(crossing.body[3:-2])
                with self.assertRaises(Rejected):
                    crossing.checked(BIN)
        self.assertEqual((changed, detected), (2628, 2628))
        # Valid, unchanged metadata with just one pressure from elsewhere.
        mixed = old.copy()
        mixed[12] = 335
        crossing = synthetic(1, mixed, 2, 2, start=1000, finish=1500)
        unguarded = stand_joint.receive(crossing.body, stable(0).body, convention=BIN,
                                       trust=CLOCK, now=1500)
        self.assertEqual(unguarded.pressure[0].raw, 335)
        with self.assertRaises(Rejected):
            read(crossing)

    def test_faults_order_and_time(self):
        base = stable(1)
        for field in ("before", "body", "after"):
            value = getattr(base, field)
            for i in range(8*len(value)):
                corrupt = bytearray(value)
                corrupt[i//8] ^= 1 << (i % 8)
                with self.assertRaises(Rejected):
                    read(replace(base, **{field: bytes(corrupt)}))
            for bad in (None, bytearray(value), value[:-1], value+b"\0",
                        framed(b"\1\x83\2"), framed(b"\2"+value[1:-2])):
                with self.assertRaises(Rejected):
                    read(replace(base, **{field: bad}))
        for bad in (replace(base, before=base.after, after=base.before),
                    replace(base, before=stable(0).before, after=stable(0).after),
                    replace(base, start=499), replace(base, finish=999),
                    replace(base, finish=4000), stable(1, epoch=2)):
            with self.assertRaises(Rejected):
                read(bad, now=max(1500, bad.finish))
        with self.assertRaises(Rejected):
            read(base, replace(stable(0), before=base.before))
        with self.assertRaises(Rejected):
            read(base, now=1499)
        with self.assertRaises(Rejected):
            read(base, now=14000)

    def test_wrap_and_limits(self):
        for old in (65535, 0xffffffff):
            self.assertEqual(read(stable(1, revision=(old+1) & 0xffffffff),
                                  stable(0, revision=old)).run_mask, 6)
            with self.assertRaises(Rejected):
                read(replace(stable(1, revision=(old+1) & 0xffffffff),
                             before=stable(0, revision=old).before))
        # Explicit limit: an already mixed source with a new valid CRC,
        # or a complete replay of the three replies, can agree throughout.
        # Do not infer provenance from matching markers.
        mixed = words(1)
        mixed[12] = 350
        unobservable = synthetic(1, mixed, 1, 1, start=1000, finish=1500)
        self.assertEqual(read(unobservable).pressure[0].raw, 350)
        reused = replace(stable(1), before=stable(0, revision=65537).before)
        self.assertEqual(read(reused), read(stable(1)))

    def test_reader_phase_cost(self):
        # Publication every second. Artificial gaps from the sample of END
        # to the sample of BEGIN. This is not a modem performance estimate.
        for gap, expected in ((100, 900), (500, 500), (900, 100), (1000, 0), (1300, 0)):
            accepted = 0
            base = stable(1)
            after = [stable(i).after for i in (1, 2, 3)]
            for phase in range(1000):
                index = (phase+gap)//1000
                capture = replace(base, after=after[index], start=phase, finish=phase+gap)
                try:
                    capture.checked(BIN)
                except Rejected:
                    self.assertNotEqual(index, 0)
                else:
                    accepted += 1
            self.assertEqual(accepted, expected)

    def test_replay_softfbs(self):
        # Screen captures, not a wire trace. Simulate an independent clock
        # for each pair. An epoch transition needs a NEW reference, and
        # must never contribute a measurement itself.
        path = Path(__file__).resolve().parents[1]/"docs/reports/oshsky-stand-guard-20270102.csv"
        with path.open(newline="") as source:
            header, *rows = csv.reader(source)
        self.assertEqual(header[0], "mode")
        self.assertEqual({row[0] for row in rows}, {"overlap", "stable"})
        for mode in ("overlap", "stable"):
            previous = None
            transitions = []
            for label, *fields in rows:
                if label != mode:
                    continue
                values = tuple(map(int, fields))
                self.assertEqual(len(values), 80)
                capture = synthetic(values[78], values[:78], *values[78:], start=0, finish=500)
                image = capture.checked(BIN)
                n = image.revision
                # Groups of three pulses. The final main row is drive 3 again.
                def count(start):
                    return min(3, max(0, n-start+1))

                extra = (0, int(n >= 7), int(n >= 25), int(n >= 19)) if mode == "overlap" else (0,)*4
                main = (count(1), count(7), count(13)+count(25), count(19))
                self.assertEqual(values[71:75], tuple(a+b for a, b in zip(main, extra)))
                self.assertEqual(values[11:23:3], tuple(map(count, (4, 10, 16, 22))))
                self.assertEqual(image.epoch, 1+sum(extra))
                if previous is None:
                    previous = capture
                    continue
                old = previous.checked(BIN)
                self.assertGreaterEqual(n, old.revision)
                start = max(1, int((image.stamp - old.stamp).total_seconds()))*1000
                current = replace(capture, start=start, finish=start+500)
                clock = replace(CLOCK, boot=old.epoch, effective_ms=millis(old.stamp, 180))
                if image.epoch != old.epoch:
                    with self.assertRaisesRegex(Rejected, "reference"):
                        read(current, previous, current.finish, clock)
                    transitions.append(image.epoch)
                elif n == old.revision or image.stamp == old.stamp:
                    with self.assertRaisesRegex(Rejected, "publication sequence"):
                        read(current, previous, current.finish, clock)
                else:
                    result = read(current, previous, current.finish, clock)
                    if old.revision >= 27:
                        self.assertFalse(any(result.pressure))
                        for group in (result.states, result.faults, result.hz_tenths):
                            self.assertEqual(group, (None,)*4)
                previous = capture
            self.assertGreater(previous.checked(BIN).revision, 28)
            self.assertEqual(transitions, [2, 3, 4] if mode == "overlap" else [])


if __name__ == "__main__":
    unittest.main()

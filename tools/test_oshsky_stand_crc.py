"""Single-response cases. All requests stay inside the stream simulator."""
import csv
import unittest
from dataclasses import replace
from pathlib import Path
from struct import pack

from oshsky_gateway_lab import stand_crc as lab, stand_joint
from oshsky_gateway_lab.drain_trials import framed
from oshsky_gateway_lab.station_rtc import millis
from oshsky_gateway_lab.zero_stream import ReadStream, Rejected, valid_crc
from test_oshsky_stand_joint import BIN, CLOCK, words


PROFILE = lab.Profile.CRC16
REQUEST = framed(pack(">BBHH", 1, 3, 3000, 80))


def sample(second, **kwargs):
    return lab.reply(lab.publish(words(second, **kwargs), PROFILE))


def read(current, prior, now=1500, trust=CLOCK):
    return lab.receive(current, prior, profile=PROFILE, convention=BIN, trust=trust, now=now)


class StandCRC(unittest.TestCase):
    def test_one_fc03(self):
        frame = sample(1)
        self.assertEqual((len(REQUEST), len(frame)), (8, 165))
        self.assertEqual(frame[-6:-2], bytes.fromhex("00 17 00 58"))
        self.assertEqual(frame[:3], b"\1\3\xa0")
        for split in range(1, 165):
            stream = ReadStream()
            self.assertEqual(stream.request(REQUEST, 1000), REQUEST)
            self.assertIsNone(stream.reply(frame[:split], 1050))
            self.assertEqual(stream.reply(frame[split:], 1200), frame)
        values = read(frame, sample(0))
        self.assertEqual(values.run_mask, 6)
        self.assertEqual(values.hz_tenths, (0, 373, 5990, 0))
        self.assertEqual(values.faults, (0, 0, 5, 9))
        self.assertEqual([row.raw for row in values.pressure], [200, 330, 357, 1000])
        self.assertEqual(values.alarms, 0x800004)
        self.assertEqual(values, stand_joint.receive(stand_joint.wire(words(1)), stand_joint.wire(words(0)),
                                                    convention=BIN, trust=CLOCK, now=1500))

    def test_same_edges_and_new_transport_crc(self):
        original = lab.publish(words(1), PROFILE)
        other = lab.publish([v ^ 256 for v in words(1)], PROFILE)
        count = 0
        for start in range(3, 75):
            for stop in range(start+1, 76):
                a, b = start*2, stop*2
                mixed = original[:a]+other[a:b]+original[b:]
                self.assertEqual(mixed[:6], mixed[150:156])
                with self.assertRaisesRegex(Rejected, "source"):
                    lab.checked(lab.reply(mixed), PROFILE)
                count += 1
        self.assertEqual(count, 2628)

    def test_changing_every_byte_and_bit(self):
        original = lab.publish(words(1), PROFILE)
        for i in range(160):
            for mask in (255, 1, 2, 4, 8, 16, 32, 64, 128):
                body = bytearray(original)
                body[i] ^= mask
                with self.assertRaisesRegex(Rejected, "source"):
                    lab.checked(lab.reply(bytes(body)), PROFILE)

    def test_invalid_frames_and_formats(self):
        frame = sample(1)
        for cut in range(165):
            with self.assertRaisesRegex(Rejected, "transport"):
                lab.checked(frame[:cut], PROFILE)
        for i in range(1320):
            damaged = bytearray(frame)
            damaged[i//8] ^= 1 << (i%8)
            with self.assertRaisesRegex(Rejected, "transport"):
                lab.checked(bytes(damaged), PROFILE)
        for bad in (bytearray(frame), frame+b"\0", framed(b"\1\x83\2"), framed(b"\2"+frame[1:-2]),
                    framed(b"\1\4"+frame[2:-2]), framed(b"\1\3\x9c"+frame[3:-2]), None):
            with self.assertRaisesRegex(Rejected, "transport"):
                lab.checked(bad, PROFILE)
        body = frame[3:-2]
        for bad in (body[:156]+b"\xff\xff"+body[-2:],
                    body[:156]+body[-2:]+body[-4:-2], body[:2][::-1]+body[2:],
                    body[2:4]+body[:2]+body[4:], lab.publish(words(1), lab.Profile.CRC32)):
            with self.assertRaisesRegex(Rejected, "source"):
                lab.checked(lab.reply(bad), PROFILE)
        with self.assertRaises(Rejected):
            lab.checked(frame, lab.Profile.CRC32)
        with self.assertRaises(Rejected):
            lab.checked(frame, None)

    def test_interrupted_copy(self):
        before, after = (lab.publish(words(t), PROFILE) for t in (1, 2))
        mixed = 0
        for left, right in ((before, after), (after, before)):
            for cut in range(2, 160, 2):
                partial = left[:cut]+right[cut:]
                if partial in (before, after):
                    continue
                mixed += 1
                with self.assertRaises(Rejected):
                    lab.checked(lab.reply(partial), PROFILE)
        self.assertEqual(mixed, 158)

    def test_age_history_and_limits(self):
        old, new = sample(0), sample(1)
        for a, b, now in ((old, old, 1500), (new, new, 1500), (old, new, 1500),
                          (new, old, 3750), (new, old, 13000), (sample(1, epoch=2), old, 1500)):
            self.assertTrue(valid_crc(a))
            self.assertEqual(lab.checked(a, PROFILE)[3:-2], a[3:-6])
            with self.assertRaises(Rejected):
                read(a, b, now)
        with self.assertRaises(Rejected):
            read(new, framed(old[:-4]+b"\xff\xff"))
        for n in (65535, 0xffffffff):
            self.assertEqual(read(sample(1, revision=(n+1) & 0xffffffff),
                                  sample(0, revision=n)).run_mask, 6)
        self.assertEqual(read(new, old, 3749).age_ms[1], 2999)
        body = words(1)
        body[12] = 335
        already_mixed = lab.reply(lab.publish(body, PROFILE))
        self.assertEqual(read(already_mixed, old).pressure[0].raw, 335)
        with self.assertRaises(Rejected):
            read(framed(already_mixed[:-6]+new[-6:-2]), old)

    def test_saved_softfbs(self):
        # The panel supplied 80 words, not transport bytes or calibration.
        # Recreate one simulated response per screen and use synthetic timing.
        path = Path(__file__).resolve().parents[1]/"docs/reports/oshsky-stand-crc-20270102.csv"
        with path.open(newline="") as source:
            header, *rows = csv.reader(source)
        self.assertEqual(header[-2:], ["crc_lo", "crc_hi"])
        self.assertEqual({x[0] for x in rows}, {"stable", "overlap"})
        for mode in ("stable", "overlap"):
            prior, old = None, None
            breaks = []
            distinct = []
            extra = (0,)*4
            for label, *values in rows:
                if label != mode:
                    continue
                row = tuple(map(int, values))
                # Preserve the checksum words FROM THE SCREEN. Recalculating
                # them before checking would just test our own encoder.
                payload = lab.WORDS.pack(*row)
                if not distinct or payload != distinct[-1]:
                    distinct.append(payload)
                current = lab.reply(payload)
                checked = lab.checked(current, PROFILE)
                image = stand_joint.decode(checked, convention=BIN)
                self.assertEqual(payload, lab.publish(image.words, PROFILE))
                # Count a scheduled pulse exactly once. Compare excess by
                # drive on every captured revision. The overlap slot depends
                # on scan timing, so do not borrow a previous run's pattern.
                n = image.revision
                def pulses(first):
                    return min(3, max(0, n-first+1))

                planned = (pulses(1), pulses(7), pulses(13)+pulses(25), pulses(19))
                self.assertEqual(row[11:23:3], tuple(map(pulses, (4, 10, 16, 22))))
                surplus = tuple(x-y for x, y in zip(row[71:75], planned, strict=True))
                self.assertTrue(all(x >= y for x, y in zip(surplus, extra, strict=True)))
                self.assertEqual(image.epoch, 1+sum(surplus))
                if prior is not None:
                    self.assertGreaterEqual(image.revision, old.revision)
                    gap = int((image.stamp-old.stamp).total_seconds())
                    now = max(1, gap)*1000+500
                    clock = replace(CLOCK, boot=old.epoch, effective_ms=millis(old.stamp, 180))
                    if image.epoch != old.epoch:
                        with self.assertRaisesRegex(Rejected, "reference"):
                            read(current, prior, now, clock)
                        self.assertEqual(sum(surplus)-sum(extra), 1)
                        drive = next(i+1 for i in range(4) if surplus[i] != extra[i])
                        breaks.append((n, drive))
                    elif image.revision == old.revision or gap <= 0:
                        with self.assertRaisesRegex(Rejected, "publication sequence"):
                            read(current, prior, now, clock)
                    else:
                        result = read(current, prior, now, clock)
                        if old.revision >= 27:
                            self.assertFalse(any(result.pressure))
                            self.assertEqual(result.hz_tenths, (None,)*4)
                prior, old, extra = current, image, surplus
            # A single change of the source while the 80 words are being
            # copied. Try both directions for each distinct screen pair.
            for a, b in zip(distinct, distinct[1:]):
                for left, right in ((a, b), (b, a)):
                    for offset in range(2, 160, 2):
                        mixed = left[:offset]+right[offset:]
                        if mixed not in (a, b):
                            with self.assertRaisesRegex(Rejected, "source"):
                                lab.checked(lab.reply(mixed), PROFILE)
            self.assertGreater(old.revision, 28)
            self.assertEqual(old.words[11:23:3], (3, 3, 3, 3))
            self.assertEqual(old.words[71:75], (3, 3, 6, 3) if mode == "stable" else (3, 4, 8, 3))
            self.assertEqual(breaks, [] if mode == "stable" else [(7, 2), (13, 3), (25, 3)])


if __name__ == "__main__":
    unittest.main()

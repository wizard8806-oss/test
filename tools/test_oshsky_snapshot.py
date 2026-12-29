"""Checks for an isolated telemetry image, including cases it cannot resolve."""
import csv
from dataclasses import replace
from math import comb
from pathlib import Path
import unittest

from oshsky_gateway_lab.association import SIZES
from oshsky_gateway_lab.drain_trials import framed, request, response
from oshsky_gateway_lab.snapshot import (
    Image, SIZE, assess, compact_trials, decode, encode, overlaps,
)
from oshsky_gateway_lab.zero_stream import ReadStream, Rejected, valid_crc


BASE = Image(40, 5, 1, 232, 1, 0, 287, 2, 0)
P = (1, 232, 1)
F = (287, 2)
NEXT = BASE.publish(pressure=P, drive=F)


def status(image, base=BASE):
    return assess(encode(image.words()), base)


class Publication(unittest.TestCase):
    def test_fc03_one_request_and_every_cut(self):
        self.assertNotIn(SIZE, SIZES)
        frame = encode(NEXT.words())
        self.assertEqual(len(frame), 27)
        self.assertTrue(valid_crc(frame))
        for prefix in (b"", b"\x00"):
            data = prefix + frame
            self.assertEqual(decode(data), NEXT)
            for cut in range(1, len(data)):
                parser = ReadStream()
                parser.request(request(SIZE), 0)
                self.assertIsNone(parser.reply(data[:cut], 277))
                self.assertEqual(parser.reply(data[cut:], 344), frame)

    def test_malformed_and_foreign(self):
        frame = encode(NEXT.words())
        for data in (b"", b"\0", frame[:-1], frame + b"\x00", b"\x00\x00" + frame,
                     framed(bytes((1, 0x83, 2))), response(27, 3000), response(7, 3000),
                     frame + frame, frame[:-1] + bytes([frame[-1] ^ 1])):
            with self.assertRaises(Rejected):
                decode(data)
        self.assertEqual(assess(frame[:-1] + bytes([frame[-1] ^ 1]), BASE), "CRC")

    def test_unchanged_values_can_be_new(self):
        ref = BASE
        for _ in range(10):
            image = ref.publish(pressure=P, drive=F)
            self.assertEqual(status(image, ref), "advanced")
            ref = image
        self.assertEqual(status(ref, ref), "repeat")
        self.assertEqual(status(BASE, ref), "old or uncertain")
        self.assertEqual(status(replace(BASE, pressure=424)), "version conflict")

    def test_wrap_restart_or_missing_reference(self):
        before = replace(BASE, version=65534)
        after = before.publish(pressure=P, drive=F)
        self.assertEqual(after.version, 0)
        self.assertEqual(status(after, before), "advanced")
        self.assertEqual(status(before, after), "old or uncertain")
        self.assertEqual(status(replace(BASE, version=40 + 32768)), "old or uncertain")
        self.assertEqual(status(replace(NEXT, session=6)), "session changed")
        self.assertEqual(status(NEXT, None), "unknown")
        # A complete turn of this version space destroys ordering information.
        self.assertEqual((BASE.version + 2 * 32768) & 65535, BASE.version)

    def test_each_input_has_its_own_age(self):
        for kwargs in (dict(pressure=P), dict(drive=F)):
            prev = BASE
            result = []
            for _ in range(10):
                image = prev.publish(**kwargs)
                result.append(status(image, prev))
                prev = image
            self.assertEqual(result, ["advanced"] * 2 + ["aged input"] * 8)
            fresh = prev.publish(pressure=P, drive=F)
            self.assertEqual(status(fresh, prev), "advanced")
        expired = replace(BASE, pressure_age=65535, hz_age=65535).publish()
        self.assertEqual((expired.pressure_age, expired.hz_age), (65535, 65535))

    def test_unusable_source_and_zero_hz(self):
        for pressure in ((0, 232, 1), (5, 232, 1), (1, 232, 0)):
            self.assertEqual(status(BASE.publish(pressure=pressure)), "pressure quality")
        for drive in ((0, 2), (17, 1), (17, 0)):
            self.assertEqual(status(BASE.publish(drive=drive)), "drive quality")
        self.assertEqual(status(BASE.publish(drive=(0, 1))), "advanced")

    def test_older_than_retry_but_newer_than_last_seen(self):
        unseen = NEXT
        latest = NEXT.publish(pressure=(2, 248, 1), drive=(321, 2))
        self.assertEqual(status(unseen), "advanced")
        self.assertEqual(status(unseen, latest), "old or uncertain")
        self.assertEqual(status(latest, unseen), "advanced")

    def test_crc_and_matching_versions_do_not_fix_a_bad_source_copy(self):
        newer = NEXT.publish(pressure=(1, 255, 1), drive=(295, 2))
        mixed = replace(newer, pressure=NEXT.pressure)
        self.assertNotIn(mixed, (NEXT, newer))
        self.assertEqual(status(mixed), "advanced")
        words = newer.words()
        self.assertEqual(assess(encode((*words[:-1], 42)), BASE), "inconsistent")
        self.assertEqual(status(replace(newer, version=43)), "inconsistent")


class ConcurrentRead(unittest.TestCase):
    def test_compact_image_and_bank_change(self):
        self.assertEqual(compact_trials(), dict(total=comb(16, 8), mixed=5976, split=4290,
                                                switching=1278, pinned=0))

    def test_each_word_atomic_one_publication(self):
        for mode, edges, mixed, blocked in (
                ("one", False, 520652, 0), ("mirror", False, 226156, 335920),
                ("guarded", False, 0, 2496132), ("guarded", True, 723603, 1704793)):
            counts = overlaps(mode, edges_first=edges)
            self.assertEqual(sum(counts.values()), comb(24 if mode == "guarded" else 22, 11))
            self.assertEqual((counts["mixed"], counts["blocked"]), (mixed, blocked))
            self.assertGreater(counts["consistent"], 0)

    def test_gateway_both_origins_look_advanced(self):
        path = Path(__file__).resolve().parents[1] / "docs/reports/oshsky-snapshot-gateway-20261229.csv"
        with path.open(encoding="utf8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        cases = {(r["source"], int(r["delay_ms"]), int(r["gap_ms"])): r for r in rows}
        self.assertEqual((len(rows), len(cases)), (8, 8))
        for wait in (3000, 10000):
            for gap in (0, 67):
                for origin in ("old", "new"):
                    row = cases[origin, wait, gap]
                    self.assertGreaterEqual(int(row["actual_wait_ms"]), wait)
                    self.assertEqual(int(row["input_bytes"]), SIZE + int(gap != 0))
                    self.assertEqual((row["previous_version"], row["received_version"], row["result"]),
                                     ("40", "42", "advanced"))

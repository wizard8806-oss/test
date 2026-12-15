"""Test the r1n selection against the shared predecessor and saved r1m audit."""
import hashlib
import json
import struct
import unittest
from pathlib import Path

from prepare_oshsky_r1n import compare_saved, indexed, prepare, selection

ROOT = Path(__file__).resolve().parents[1]
PREVIOUS = ROOT / "source/plc/station_MC_CM55_900G_04.pdw"
REVIEW = ROOT / "docs/reports/assets/oshsky-plc-audit-20261215/audit.json"


class CandidateTests(unittest.TestCase):
    def setUp(self):
        self.review = json.loads(REVIEW.read_text(encoding="utf-8"))
        _, self.codes = indexed(PREVIOUS.read_bytes())

    def test_save_as_new_key_and_changed_payload(self):
        raw = PREVIOUS.read_bytes()
        part, _ = indexed(raw)
        copy = bytearray(raw)
        first, second, end = (part[k] for k in ("first", "second", "checksum"))

        def seal():
            total = sum(copy[first + 4:second]) + sum(copy[second + 4:end])
            struct.pack_into("<H", copy, end, total & 0xffff)
            return bytes(copy)

        for start, stop in ((first + 4, second), (second + 4, end)):
            for offset in range(start, stop):
                copy[offset] ^= (offset - start) % 256
        changed = seal()
        self.assertNotEqual(changed, raw)
        self.assertEqual(compare_saved(raw, changed), hashlib.sha256(changed).hexdigest())
        copy[second + 31] ^= 1
        with self.assertRaisesRegex(ValueError, "data image"):
            compare_saved(raw, seal())

    def test_selection_by_full_id(self):
        selected = selection(self.codes, self.review)
        self.assertEqual(len(selected), 24)
        self.assertEqual(sum(map(len, selected.values())), 2 * 147)
        self.assertEqual([k for k in selected if k.startswith("70.05")],
                         ["70.05 SELECT_PUMP1#1", "70.05 SELECT_PUMP2#1"])

    def test_one_of_duplicate_numbers_missing(self):
        del self.codes["70.05 SELECT_PUMP2#1"]
        with self.assertRaisesRegex(ValueError, "24 reviewed"):
            selection(self.codes, self.review)

    def test_changed_word_count(self):
        self.codes["70.05 SELECT_PUMP2#1"] += b"\x00\x00"
        with self.assertRaisesRegex(ValueError, "oldManual"):
            selection(self.codes, self.review)

    def test_unexpected_consumer(self):
        for field in ("otherReaders", "otherWriters", "hmi", "opc", "otherAlignedMentions"):
            with self.subTest(field=field):
                group = self.review["groups"]["orphanBoot"]
                old = group[field]
                group[field] = ["new reference"]
                with self.assertRaisesRegex(ValueError, "orphanBoot"):
                    selection(self.codes, self.review)
                group[field] = old

    def test_previous_revision_cannot_be_built_as_r1n(self):
        with self.assertRaisesRegex(ValueError, "Different source"):
            prepare(PREVIOUS, PREVIOUS)


if __name__ == "__main__":
    unittest.main()

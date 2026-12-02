"""Focused read-only writer-audit regression tests; no PLC connection."""
import unittest
from audit_oshsky_remote_writers import decode, writes, overlaps, possible_values
from build_cascade_r10 import r, w

class WriterAuditTests(unittest.TestCase):
    def test_copied_pointer_retains_all_possible_addresses(self):
        defs = {20:[("copy",10)],10:[("const",3639),("const",3640)]}
        self.assertEqual(possible_values(20,{},defs),{3639,3640})

    def test_unknown_pointer_is_not_assumed_zero(self):
        self.assertIsNone(possible_values(20,{}, {20:[("copy",10)]}))
        self.assertIsNone(possible_values(20,{}, {20:[("copy",20)]}))

    def test_unknown_instruction_is_not_silently_skipped(self):
        with self.assertRaises(ValueError):
            decode(w(0x4fe8, 0xf123, r(3640)))

    def test_truncation_is_rejected(self):
        with self.assertRaises(ValueError):
            decode(w(0x4fe8, 0xf4ce, r(100), r(3639)))

    def test_block_reaches_protected_word(self):
        effects = writes(decode(w(0x4fe8, 0xf4ce, r(100), r(3639), 1)))
        self.assertTrue(overlaps(effects[0], {r(3640)}))
        self.assertFalse(overlaps(effects[0], {r(3641)}))

    def test_double_move_reaches_second_word(self):
        effects = writes(decode(w(0x4fe8, 0xf4ad, 0, r(100), r(3639))))
        self.assertTrue(overlaps(effects[0], {r(3640)}))

    def test_unreviewed_double_addressing_is_rejected(self):
        with self.assertRaises(ValueError):
            writes(decode(w(0x4fe8, 0xf4ad, 1, r(100), r(3639))))

    def test_operand_that_looks_like_opcode_is_not_decoded_as_instruction(self):
        effects = writes(decode(w(0x4fe8, 0xf5ac, 0xf31b, r(100))))
        self.assertEqual(len(effects), 1)
        self.assertEqual(effects[0]["start"], r(100))

    def test_worker_has_exact_eight_word_scratch_range(self):
        effects = writes(decode(w(0x4fe8, 0xf31b, r(3500), r(3639))))
        self.assertEqual(effects[0]["count"], 8)
        self.assertTrue(overlaps(effects[0], {r(3640)}))

if __name__ == "__main__":
    unittest.main()

"""Check native text-state isolation; no SKTOOL or hardware execution."""
import unittest
import hashlib
import struct
from unittest.mock import patch

from patch_oshsky_muted_alarm_caption import OLD, NEW, build, caption_properties
from build_oshsky_selective_hmi import qs, word
from repair_skm_section_index import read_directory


def properties():
    labels = ["Неизвестно", "Аварий нет", "Есть авария", OLD, "Нет связи", "Неверная карта"]
    values = ["0"] * 80
    values[19] = "MD_MAIN_ALARM"
    values[22:25] = ["LW800", "LW800#0#1#100#800#LW#1#", str(len(labels))]
    values += ["0", "38+52+63", "38+52+63", "38+52+63"] * len(labels)
    values += ["0"]
    values += ["244+247+248", "0", "24"] * len(labels)
    for label in labels:
        values += ["24", label, "Arial"] * 5
    return values


class MutedAlarmCaptionTests(unittest.TestCase):
    def test_longer_caption_relocates_native_directory_and_eof(self):
        values = properties()
        body = word(len(values)) + b"".join(qs(v) for v in values)
        start = 160
        directory_at = start + len(body) + 100
        size = directory_at + 196
        raw = bytearray(size)
        raw[start:start + len(body)] = body
        entries = [100] * 22 + [directory_at - 16, size]
        struct.pack_into(">Q", raw, 92, directory_at)
        struct.pack_into(">I24Q", raw, directory_at, 24, *entries)
        raw = bytes(raw)
        mirror = qs("LocalWord[800]=current==0u?1:(alarm_muted?3:2);")
        with patch("patch_oshsky_muted_alarm_caption.SOURCE", hashlib.sha256(raw).hexdigest()), \
             patch("patch_oshsky_muted_alarm_caption.macro_mirrors", return_value=(mirror, mirror)), \
             patch("patch_oshsky_muted_alarm_caption.record", return_value=(start, body, 0, len(body), values)), \
             patch("patch_oshsky_muted_alarm_caption.verify"):
            output = build(raw, 1, "MD_MAIN_ALARM")
        delta = 5 * (len(NEW) - len(OLD)) * 2
        directory = read_directory(output)
        self.assertEqual(len(output), size + delta)
        self.assertEqual(directory["offset"], directory_at + delta)
        self.assertEqual(directory["entries"], entries[:22] + [entries[22] + delta, size + delta])

    def test_only_muted_active_state_changes_other_states_and_bindings_remain(self):
        source = properties()
        original = list(source)
        output = caption_properties(source)
        changed = [i for i in range(len(source)) if output[i] != source[i]]
        self.assertEqual(len(changed), 5)
        self.assertTrue(all(source[i] == OLD and output[i] == NEW for i in changed))
        self.assertEqual(source, original)
        for caption in ("Аварий нет", "Есть авария", "Нет связи", "Неверная карта"):
            self.assertEqual(output.count(caption), 5)
        self.assertEqual(output[:80], source[:80])

    def test_unrecognized_binding_or_state_is_rejected(self):
        for index, value in ((22, "LW801"), (23, "LW801#"), (24, "3"),
                             (81 + 7 * 6 + 15 * 3 + 1, "Нет связи")):
            source = properties()
            source[index] = value
            with self.assertRaises(ValueError):
                caption_properties(source)

    def test_unknown_native_source_is_rejected(self):
        with self.assertRaises(ValueError):
            build(b"unreviewed project", 1, "MD_MAIN_ALARM")


if __name__ == "__main__":
    unittest.main()

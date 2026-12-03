"""Check native text-state isolation; no SKTOOL or hardware execution."""
import unittest

from patch_oshsky_muted_alarm_caption import OLD, NEW, build, caption_properties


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

"""Exercise the offline DA evidence check without connecting to OPC."""
import csv
import io
import unittest

from check_oshsky_da_rights import BINDINGS, expected_items, inspect_export


def export(rows):
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(["item", "access_rights", "hresult"])
    writer.writerows(rows)
    return out.getvalue().encode("utf-8-sig")


class RightsTests(unittest.TestCase):
    def setUp(self):
        self.good = [(item, 1, 0) for item in expected_items()]

    def test_complete_and_reordered(self):
        records = [(item, "0x00000001", "0x0") for item, _, _ in reversed(self.good)]
        self.assertTrue(inspect_export(export(records))["all117ReadOnly"])

    def test_old_profile_fails_at_five_words(self):
        with BINDINGS.open(encoding="utf-8-sig", newline="") as source:
            old = list(csv.DictReader(source))
        rw = [r for r in old if r["permission"] == "ReadWrite"]
        self.assertEqual({int(r["pdu"]) for r in rw}, {2100, 3640, 3641, 3792, 3793})
        result = inspect_export(export([(r["item"], 3 if r in rw else 1, 0) for r in old]))
        self.assertEqual(result["notReadOnly"], [r["item"] for r in rw])
        self.assertFalse(result["all117ReadOnly"])

    def test_missing_wrong_or_duplicate_item(self):
        self.assertFalse(inspect_export(export(self.good[:-1]))["all117ReadOnly"])
        for extra in (self.good[0], ("other", 1, 0)):
            with self.assertRaises(ValueError):
                inspect_export(export(self.good[:-1] + [extra]))

    def test_error_or_missing_right_cannot_pass(self):
        for flags, hr in [(1, "0x80004005"), (1, ""), ("", 0), (0, 0), (2, 0), (5, 0)]:
            with self.subTest(flags=flags, hr=hr):
                rows = self.good[1:] + [(self.good[0][0], flags, hr)]
                self.assertFalse(inspect_export(export(rows))["all117ReadOnly"])

    def test_map_itself_is_not_an_observation(self):
        with self.assertRaises(ValueError):
            inspect_export(BINDINGS.read_bytes())


if __name__ == "__main__":
    unittest.main()

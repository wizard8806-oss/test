import struct
import unittest

from build_native_operator_console_01 import string
from patch_oshsky_navigation_access import TARGETS, patch_navigation


def fixture():
    pages = bytearray(b"unrelated-page-header")
    callbacks = {}
    for index, (name, body) in enumerate(TARGETS.items(), 100):
        data = bytearray(141)
        struct.pack_into("<qq", data, 67, -1, index)
        pages += struct.pack("<H", 4) + string(name) + data
        callbacks[index] = "begin " + body + " end."
    return bytes(pages) + b"unchanged-command-objects", callbacks


class NavigationAccessTests(unittest.TestCase):
    def test_only_seven_view_objects_receive_operator_acl(self):
        source, callbacks = fixture()
        result = patch_navigation(source, callbacks)
        expected = source
        policy = struct.pack("<BIqB", 3, 1, 0, 0)
        for name in TARGETS:
            marker = struct.pack("<H", 4) + string(name)
            at = expected.index(marker) + len(marker) + 62
            expected = expected[:at] + policy + expected[at + 5:]
        self.assertEqual(result, expected)
        self.assertEqual(patch_navigation(result, callbacks), result)

    def test_command_or_changed_callback_is_rejected(self):
        source, callbacks = fixture()
        for body in ("begin OshRemotePrepare(1,GetClientName); end.",
                     "begin R4OpenTrend(GetClientName,0,0,1); WritePLC; end."):
            changed = dict(callbacks)
            changed[100] = body
            with self.assertRaises(ValueError):
                patch_navigation(source, changed)

    def test_missing_duplicate_and_unknown_policy_are_rejected(self):
        source, callbacks = fixture()
        name = next(iter(TARGETS))
        marker = struct.pack("<H", 4) + string(name)
        at = source.index(marker) + len(marker) + 62
        for bad in (source.replace(marker, b"X" * len(marker)),
                    source + marker, source[:at] + b"\x02" + source[at + 1:]):
            with self.assertRaises(ValueError):
                patch_navigation(bad, callbacks)


if __name__ == "__main__":
    unittest.main()

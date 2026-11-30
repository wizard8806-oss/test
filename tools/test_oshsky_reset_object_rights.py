"""Check the five reset controls against an Operator ACL saved by Simple-Scada Editor."""
import argparse
from pathlib import Path
import struct

from build_native_operator_console_01 import string
from build_oshsky_selective_scada import RESET_BUTTONS, with_reset_operator_access


def location(data, name):
    marker = b"\x04\x00" + string(name)
    assert data.count(marker) == 1
    return data.index(marker) + len(marker) + 62


def check(before, native):
    original = before.read_bytes()
    calibrated = native.read_bytes()
    pos = location(original, "R3ResetConfirm")
    assert original[:pos] == calibrated[:pos]
    width = len(calibrated) - len(original) + 5
    acl = calibrated[pos:pos + width]
    assert struct.unpack("<BIqB", acl) == (3, 1, 0, 0)
    assert original[pos + 5:] == calibrated[pos + width:]
    expected = original
    for name in RESET_BUTTONS:
        pos = location(expected, name)
        assert expected[pos:pos + 5] == bytes(5)
        expected = expected[:pos] + acl + expected[pos + 5:]
    assert with_reset_operator_access(original) == expected
    assert with_reset_operator_access(calibrated) == expected
    assert with_reset_operator_access(expected) == expected
    pos = location(expected, "R3Reset1")
    other_user = expected[:pos + 5] + struct.pack("<q", 7) + expected[pos + 13:]
    try:
        with_reset_operator_access(other_user)
    except ValueError as error:
        assert "R3Reset1" in str(error)
    else:
        raise AssertionError("An existing custom policy was overwritten")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original_pages", type=Path)
    parser.add_argument("editor_pages_with_confirm_only", type=Path)
    args = parser.parse_args()
    check(args.original_pages, args.editor_pages_with_confirm_only)
    print("PASS: five native Operator ACLs, other bytes, rerun and existing policy")

"""Check identities needed by native assembly of local STOP/AUTO recovery."""
import struct
from unittest.mock import patch

from build_oshsky_cascade_r3 import network_inventory


def check():
    image = bytearray(522)
    struct.pack_into("<H", image, 270, 520)
    image[512:518] = bytes.fromhex("4fe84fe84fe8")
    rows = [(512, "30.08 | VALID_STOP"),
            (514, "30.CMDL001 | LOCAL_STOP_RELEASE_REMOTE_HOLD"),
            (516, "65.CMD001 | EXISTING_SERVICE")]
    part = {"image": bytes(image)}
    with patch("build_oshsky_cascade_r3.inventory", return_value=(part, rows)):
        _, _, codes, _ = network_inventory(b"fixture")
    assert set(codes) == {"30.08 | VALID_STOP#1", "30.CMDL001", "65.CMD001"}
    assert all(body == bytes.fromhex("4fe8") for body in codes.values())

    duplicate = [rows[1], (516, "30.CMDL001 | DUPLICATE")]
    with patch("build_oshsky_cascade_r3.inventory", return_value=(part, duplicate)):
        try:
            network_inventory(b"fixture")
        except ValueError:
            pass
        else:
            raise AssertionError("Duplicate local recovery identity accepted")


if __name__ == "__main__":
    check()
    print("PASS local recovery identity, old identities and duplicate rejection")

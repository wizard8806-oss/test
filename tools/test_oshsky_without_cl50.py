"""Check actual saved native network preservation and exclusive Port2 removal."""
import argparse
from pathlib import Path

from build_oshsky_cascade_r3 import network_inventory
from build_oshsky_without_cl50 import build


def check(source):
    raw = source.read_bytes()
    result, report = build(raw)
    _, _, before, _ = network_inventory(raw)
    _, _, after, _ = network_inventory(result)
    assert report["freeWords"] == 615
    assert report["usedWords"] == 19608
    assert len(before) - len(after) == 54
    assert len(after) == 2758
    assert all(after[key] == value for key, value in before.items() if key in after)
    for prefix in ("30.", "65.", "70.", "90.", "95.", "96.AR"):
        assert {key: value for key, value in before.items() if key.startswith(prefix)} == {
            key: value for key, value in after.items() if key.startswith(prefix)
        }
    assert not any("CL50S_FC05_PORT2" in key for key in after)
    assert any("MUTE_LATCH" in key for key in after)
    assert any("PUBLISH_GENERATION_HIGH_BITS" in key for key in after)
    altered = bytearray(raw)
    altered[-1] ^= 1
    try:
        build(bytes(altered))
    except ValueError:
        pass
    else:
        raise AssertionError("Unknown source was accepted")
    assert source.read_bytes() == raw


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    check(parser.parse_args().source)
    print("PASS native frame, 2758 unchanged networks, 54 external networks removed, source guard")

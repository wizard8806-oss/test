"""Check the renamed MBP using the private, verified native OPC90 seed."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from build_oshsky_selective_opc import TAGS, build, tags_at


def check(seed):
    with TemporaryDirectory() as directory:
        target = Path(directory) / "oshsky_reset_renamed.mbp"
        assert target.stem != seed.stem
        assert build(seed, target) == 107
        with ZipFile(target) as archive:
            assert archive.testzip() is None
            assert [name for name in archive.namelist() if name.lower().endswith(".mbc")] == [target.with_suffix(".mbc").name]
        before, after = tags_at(seed), tags_at(target)
        assert {name: after[name] for name in before} == before
        assert {name: int(after[name]["Address"]) for name in after.keys() - before.keys()} == TAGS


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seed", type=Path)
    check(parser.parse_args().seed)
    print("Native MBP name, CRC, 90 original and 17 reset tags verified")

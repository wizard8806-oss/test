"""Prepare a separate 117-tag OPC profile; never import or start a poller."""
import argparse
from pathlib import Path

from build_oshsky_remote_scada import TAGS, WRITABLE
from build_oshsky_selective_opc import build as append_tags

SOURCE = "8b9152bc50d547aef1f842eb010b5613f63129fffa9a52bcbfc8f4f4d0a098ac"


def build(source, output):
    return append_tags(source, output, SOURCE, 107, TAGS, WRITABLE)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(build(args.source, args.output))

"""Separate offline copy: Operator access to seven view-only click handlers.

No page/user defaults, command ACLs, scripts, variables or OPC settings change.
Native Compile/SaveAs/reopen and real Client proof remain separate checks.
"""
import argparse
import hashlib
from pathlib import Path
import re
import shutil
import struct

from build_native_operator_console_01 import string
from build_oshsky_selective_scada import with_reset_operator_access
from patch_oshsky_scada_radio_reader import parse_scripts

TARGETS = {
    **{f"UiMessages{i}":
       "if GetClientName <> '' then GoToMessagesGroupClient(GetClientName, "
       + str(group) + ");"
       for i, group in enumerate((-1001, -1000, -1, -4))},
    **{f"UiTrendsAll{hours}": f"R4OpenTrend(GetClientName,0,0,{hours});"
       for hours in (1, 6, 24)},
}
SCRIPTS_SHA = "33f74dcc99727a44d5154388a91bbc064d3a406d8b4b3e86e355f44cb66e3380"
PAGES_SHA = {
    "43cae267bf7a821c469732d61d8a1858188de51e171cf08f6f06f117e6bdadbc",
    "ed64e72ffc2e9948e12abe1cb6c5289c29f63c58ed63734f9bff451225257f3a",
}


def patch_navigation(raw, callbacks):
    normalize = lambda text: re.sub(r"\s+", "", text).casefold()
    inherited = bytes(5)
    operator = struct.pack("<BIqB", 3, 1, 0, 0)
    for name, expected in TARGETS.items():
        marker = struct.pack("<H", 4) + string(name)
        if raw.count(marker) != 1:
            raise ValueError("Expected one view object: " + name)
        at = raw.index(marker) + len(marker) + 62
        if raw.startswith(operator, at):
            width = len(operator)
        elif raw.startswith(inherited, at):
            width = len(inherited)
        else:
            raise ValueError("Unexpected navigation ACL: " + name)
        _, event = struct.unpack_from("<qq", raw, at + width)
        if normalize(callbacks.get(event, "")) != normalize("begin " + expected + " end."):
            raise ValueError("Callback is not the reviewed view-only action: " + name)
    return with_reset_operator_access(raw, tuple(TARGETS))


def build(source, destination):
    source, destination = Path(source), Path(destination)
    if destination.exists():
        raise FileExistsError(destination)
    pages = (source / "Pages.spg").read_bytes()
    scripts = (source / "Scripts/Scripts.ssc").read_bytes()
    if (hashlib.sha256(pages).hexdigest() not in PAGES_SHA
            or hashlib.sha256(scripts).hexdigest() != SCRIPTS_SHA):
        raise ValueError("Expected reviewed saved r7 or its read-only copy")
    callbacks = {uid: "\n".join(lines)
                 for uid, _, _, lines in parse_scripts(scripts)}
    changed = patch_navigation(pages, callbacks)
    shutil.copytree(source, destination)
    (destination / "Pages.spg").write_bytes(changed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    build(args.source, args.destination)

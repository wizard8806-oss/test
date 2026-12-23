"""Identify saved Oshsky files without a PLC, panel, network or any writes.

A WinProLadder readback can omit engineering comments and use a new save key.
Match both decoded frames. A project data block is not a live retained backup.
Only a whole-file match identifies an SKM. No result authorizes a download.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct

from audit_oshsky_r1m import PDW, SKM, checked
from build_manual_no_sensor_pdw import frame, u16
from build_oshsky_stop4_capture import SOURCE as R3
from prepare_oshsky_r1n import data_image
from prepare_oshsky_r1q import CANDIDATE as R1Q_OFFLINE
from review_fatek_map32 import BASELINES

# Measured from SHA-pinned engineering files. The November native r3 is on
# Windows only. Never substitute the Cloud-generated reconstruction for it.
PROGRAMS = {
    "04": "c83284f9bdd1f4b4a2ba21e98641814ebb46e8284f2239643f57d85012b62ea3",
    "05": "b2b3e4339a9161de534e4065b21483d41d4f3274c62961358440ff5d2dc66ab1",
    "r1m": "07deb769e8223f4545b2e3279cb9b32c6ec6c7cf36243f47ea4e078110fec7d2",
    "r1q-offline": "91da96b78654cc2f2fe944db3dffd660a4d1ddd43ca7cf6a50d7570e9ee14f5d",
}
COMMON_DATA = "62e370fc4b08968f6c370bee8c6d098a6d6a5d88d4652baf29e2c5203aba5e9b"
PLC_FILES = {sha: item[0] for sha, item in BASELINES.items()} | {R3: "r3", PDW: "r1m"}
# pack_oshsky_field builds the 17 December kit from PLC_FILES. Keep it reproducible.
KNOWN_PROJECTS = PLC_FILES | {R1Q_OFFLINE: "r1q-offline"}
PANEL_FILES = {
    "13cc9f7d1c5fa59d25c0eb871a2deb3e6f1ef6ca5079be2f5828df5f9e8f5867": "4_37",
    "dffd9a6af3122827a615cb75cb148d03a8f98dedba00cdcd8378389b66e59b2f": "oshsky-original",
    "590a6583a0bab4eb4da63c7e2cc418b62f07ee4c13b3b503d6c0c8e6517b1573": "r3",
    SKM: "r1l",
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprints(raw):
    if raw[0xa0:0xa8] != b"FBs-32MC" or len(raw) < 0x106:
        raise ValueError("Expected a WinProLadder FBs-32MC PDW")
    end = 0x104 + u16(raw, 0x102)
    if (u16(raw, 0x100) != 0x1006 or end + 2 > len(raw)
            or sum(raw[0x104:end]) & 0xffff != u16(raw, end)):
        raise ValueError("Invalid project record")
    part = frame(raw)
    return digest(part["image"]), digest(data_image(part))


def inspect_plc(raw, r3_reference=None):
    whole = digest(raw)
    signature = fingerprints(raw)
    references = {key: (value, COMMON_DATA) for key, value in PROGRAMS.items()}
    if r3_reference is not None:
        references["r3"] = fingerprints(checked(r3_reference, R3))
    elif whole == R3:
        references["r3"] = signature
    return {
        "sha256": whole,
        "exact_file": KNOWN_PROJECTS.get(whole),
        "compared": list(references),
        "program_only": [k for k, v in references.items() if v[0] == signature[0]],
        "both_blocks": [k for k, v in references.items() if v == signature],
    }


def inspect_panel(raw):
    sha = digest(raw)
    return {"sha256": sha, "exact_file": PANEL_FILES.get(sha)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdw", type=Path, help="Local saved project or WinProLadder readback")
    parser.add_argument("--skm", type=Path, help="Local source, not an exported BIN")
    parser.add_argument("--r3-reference", type=Path, help="Original PLC r3 from the 26 November kit")
    parser.add_argument("--require-pair", action="store_true", help="Require exact source files r1m + r1l")
    args = parser.parse_args()
    if not (args.pdw or args.skm) or (args.r3_reference and not args.pdw):
        parser.error("Specify --pdw and/or --skm. --r3-reference requires --pdw.")
    if args.require_pair and not (args.pdw and args.skm):
        parser.error("--require-pair requires both inputs")
    report = {"scope": "local files only, no live values or download permission"}
    known = True
    try:
        if args.pdw:
            plc = report["plc"] = inspect_plc(args.pdw.read_bytes(), args.r3_reference)
            known = len(plc["both_blocks"]) == 1
        if args.skm:
            panel = report["panel"] = inspect_panel(args.skm.read_bytes())
            known = known and panel["exact_file"] is not None
        if args.require_pair:
            known = known and plc["exact_file"] == "r1m" and panel["exact_file"] == "r1l"
    except (OSError, ValueError, struct.error) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2))
    return 0 if known else 1


if __name__ == "__main__":
    raise SystemExit(main())

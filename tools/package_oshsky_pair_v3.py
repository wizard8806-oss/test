"""Portable source kit. Deterministic manifest lists the exact offline dependencies."""

import argparse
import hashlib
import json
from pathlib import Path

from package_oshsky_office_switch import packed

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "assets/scada/oshsky-pair-v3/files.json"
MODULES = (
    "_runtime",
    "build_native_operator_console_01",
    "build_oshsky_remote_scada",
    "build_oshsky_selective_opc",
    "build_oshsky_selective_scada",
    "build_radio_display_01",
    "oshsky_pair_v3_layout",
    "oshsky_pair_v3_scripts",
    "patch_oshsky_scada_radio_reader",
    "prepare_oshsky_pair_opc",
    "prepare_oshsky_pair_scada",
    "prepare_oshsky_pair_v3",
    "prepare_oshsky_station_display",
    "prepare_oshsky_trends",
    "review_masteropc_process_tags_01",
    "validate_radio_install_01",
    "verify_scada_variable_metadata_native",
)


def sources():
    names = (
        [f"tools/{n}.py" for n in MODULES]
        + [f"assets/scada/oshsky-pair-v3/Pair{n}.pas" for n in ("State", "Control", "Pump", "Station")]
        + [
            "source/scada-native-08/Pages.spg",
            "source/scada-seed-2.6.15/Pages.spg",
            "docs/reports/assets/oshsky-antenna-50684ff/replay/bindings.csv",
        ]
    )
    files = {}
    for key in sorted(names):
        data = (ROOT / key).read_bytes()
        files[key] = data if key.endswith(".spg") else data.replace(b"\r\n", b"\n")
    return files


def manifest(files):
    hashes = {key: hashlib.sha256(data).hexdigest() for key, data in files.items()}
    return (json.dumps(hashes, indent=2, sort_keys=True) + "\n").encode("ascii")


def kit():
    files = sources()
    if manifest(files) != (ROOT / MANIFEST).read_bytes().replace(b"\r\n", b"\n"):
        raise ValueError("Проверить список и контрольные суммы исходников")
    files[MANIFEST] = manifest(files)
    files["README.txt"] = (
        (ROOT / "assets/scada/oshsky-pair-v3/README.md")
        .read_text("utf8")
        .replace("\n", "\r\n")
        .encode("utf-8-sig")
    )
    return packed({"Kut-Stand-V4-Office/" + key: data for key, data in files.items()})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--manifest", action="store_true")
    args = cli.parse_args()
    content = manifest(sources()) if args.manifest else kit()
    with args.output.open("xb") as stream:
        stream.write(content)
    print(hashlib.sha256(content).hexdigest())

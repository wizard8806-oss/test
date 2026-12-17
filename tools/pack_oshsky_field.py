"""Assemble the private Oshsky kit from the exact 17 Dec Windows export, offline."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import zipfile
import zlib

from audit_oshsky_r1m import PDW, SKM
from check_oshsky_cabinet import PANEL_FILES, PLC_FILES

ASSETS = Path(__file__).resolve().parents[1] / "docs/reports/assets/oshsky-field-20261217"
ARCHIVE = "1dc83d6e3cb7cbcf7250245b81f5f696e8e7078754a2691a4f75d8476b6a2c5c"
BIN = "90d84b6c583b0e35ea19377fd372f6842d653d53d42560cc12f7a633fc461480"
SOURCE = "Ошский_ПЛК_Панель_r1m_r1l_2026-12-17"
ROOT = "Oshsky_4P/"
PROJECTS = {
    "PLC/station_4p_oshsky_reset_r1m_checked_native.pdw": PDW,
    "HMI/pump_station_4p_oshsky_reset_feedback_r1l.skm": SKM,
    "Udisk/261217121035_u-disk-prj.bin": BIN,
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify_manifest(files, name):
    expected = set(files) - {name}
    for line in files[name].decode("utf-8-sig").splitlines():
        digest, path = line.split("  ", 1)
        if path not in expected or sha(files[path]) != digest:
            raise ValueError("Unexpected or changed file: " + path)
        expected.remove(path)
    if expected:
        raise ValueError(f"Missing hashes for {sorted(expected)}")


def windows_files(source):
    # Verify the entire private artifact before opening any member.
    if sha(source) != ARCHIVE:
        raise ValueError("Expected original Windows ZIP from 17.12.2026")
    with zipfile.ZipFile(io.BytesIO(source)) as archive:
        names = archive.namelist()
        if len(names) != 28 or not all(n.startswith(SOURCE + "/") for n in names):
            raise ValueError("Unexpected Windows kit structure")
        files = {n.split("/", 1)[1]: archive.read(n) for n in names}
    verify_manifest(files, "SHA256SUMS.txt")
    for path, digest in PROJECTS.items():
        if sha(files[path]) != digest:
            raise ValueError("Project mismatch: " + path)
    dependencies = json.loads(files["HMI/dependencies.json"].decode("utf-8-sig"))
    if len(dependencies) != 5:
        raise ValueError("Expected five HMI dependencies")
    for dep in dependencies:
        content = files[dep["packagePath"]]
        if sha(content) != dep["SHA256"] or len(content) != dep["bytes"]:
            raise ValueError("HMI resource mismatch: " + dep["packagePath"])
    export = files["Udisk/261217121035_u-disk-prj.bin"]
    if not export.startswith(b"SK+102CE") or len(zlib.decompress(export[14:])) != int.from_bytes(export[10:14], "big"):
        raise ValueError("Unexpected panel model or export size")
    return files


def start_page():
    known = {}
    for hashes, device, ext, target in (
        (PLC_FILES, "ПЛК", ".pdw", PDW),
        (PANEL_FILES, "Панель", ".skm", SKM),
        ({BIN: "r1l · Above 6.0"}, "Экспорт", ".bin", BIN),
    ):
        for digest, version in hashes.items():
            known[digest] = dict(ext=ext, label=f"{device} {version}", current=digest == target)
    page = (ASSETS / "start.template.html").read_text(encoding="utf-8")
    return page.replace("__KNOWN_FILES__", json.dumps(known, ensure_ascii=False, sort_keys=True)).encode()


def assemble(source):
    files = windows_files(source)
    for name in ("00_Oshsky_PLC_HMI.pdf", "01_Sverka.xlsx"):
        files[name] = (ASSETS / name).read_bytes()
    files["00_START.html"] = start_page()
    files["SHA256-ALL.txt"] = "".join(f"{sha(files[n])}  {n}\r\n" for n in sorted(files)).encode()
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo(ROOT + name, (2026, 12, 17, 12, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
    with zipfile.ZipFile(stream) as archive:
        contents = {n.removeprefix(ROOT): archive.read(n) for n in archive.namelist()}
        if contents != files:
            raise ValueError("ZIP round trip failed")
        verify_manifest(contents, "SHA256-ALL.txt")
    return stream.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Original private ZIP from WinProLadder and SKTOOL")
    parser.add_argument("output", type=Path, help="New ZIP outside the Git repository")
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        parser.error("Keep private firmware outside this repository")
    data = assemble(args.source.read_bytes())
    with args.output.open("xb") as output:
        output.write(data)
    if args.output.read_bytes() != data:
        raise OSError("Written ZIP changed")
    print(sha(data), args.output)


if __name__ == "__main__":
    main()

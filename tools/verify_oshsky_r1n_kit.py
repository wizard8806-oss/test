"""Read-only check of an r1n candidate directory, its ZIP and an independent unpack."""
import argparse
import hashlib
import json
import stat
import zipfile
from pathlib import Path, PurePosixPath

from audit_oshsky_r1m import SKM
from prepare_oshsky_scada_hint import prepare as patched_review

NATIVE = "7ea3dbd458a81b075ccbedad26e798c58e53eada6f8697b507331f55a5124d9d"
OLD_PROGRAMS = {
    "7fb3fa4acd661d3b769e5bc711ad2c3500f12ac1b3271b292a9eccc98dcfc92d",
    "0edfc74ccf18896df29d85f1eba984ca86c47ea67718abb4a7125c750ca7d7eb",
}


def digest(stream):
    h = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        h.update(block)
    return h.hexdigest()


def file_hash(path):
    with path.open("rb") as stream:
        return digest(stream)


def checked_name(name, seen):
    key = name.casefold()
    if (key in seen or "\\" in name or ":" in name or
            any(not p or p.endswith((" ", ".")) for p in name.split("/"))):
        raise ValueError("Unsafe or duplicate path: " + name)
    seen.add(key)
    if key.endswith((".fsb", ".pfx", ".pem", ".key", ".sql", ".etl", ".pcap", ".pcapng")) or any(
            word in key for word in ("test_ro", "test_only", "radio-command-last.txt")):
        raise ValueError("Private or test artifact: " + name)


def directory(root):
    files, seen = {}, set()
    for path in root.rglob("*"):
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise ValueError("Linked path: " + str(path))
        name = path.relative_to(root).as_posix()
        checked_name(name, seen)
        if path.is_file():
            files[name] = (path.stat().st_size, file_hash(path))
    if not files:
        raise ValueError("Empty candidate tree")
    return files


def verify_files(root, archive, unpacked):
    a, b = root.resolve(), unpacked.resolve()
    if a == b or a in b.parents or b in a.parents:
        raise ValueError("Use a separate unpack directory")
    files = directory(root)
    if directory(unpacked) != files:
        raise ValueError("Extracted file set, lengths or SHA-256 differ")
    seen, actual = set(), set()
    with zipfile.ZipFile(archive) as z:
        for entry in z.infolist():
            name = entry.filename.removesuffix("/")
            checked_name(name, seen)
            if stat.S_ISLNK(entry.external_attr >> 16) or entry.flag_bits & 1:
                raise ValueError("Linked or encrypted entry")
            if entry.is_dir() and entry.file_size == 0:
                continue
            if name not in files or files[name][0] != entry.file_size:
                raise ValueError("Unexpected ZIP entry or size: " + name)
            with z.open(entry) as stream:  # full read checks the ZIP CRC too
                if digest(stream) != files[name][1]:
                    raise ValueError("ZIP content differs: " + name)
            actual.add(name)
    if actual != files.keys():
        raise ValueError("Missing entries in ZIP")
    return files


def verify_versions(files, scripts_hash, program_hash):
    if program_hash in OLD_PROGRAMS:
        raise ValueError("Old review or TEST_RO bytecode")
    for suffix, sha in ((".pdw", NATIVE), (".skm", SKM)):
        if [v[1] for n, v in files.items() if n.lower().endswith(suffix)] != [sha]:
            raise ValueError("Expected one verified project: " + suffix)
    scripts = [PurePosixPath(name) for name in files if PurePosixPath(name).name.lower() == "scripts.ssc"]
    programs = [name for name in files if PurePosixPath(name).name.lower() == "program.exs"]
    if len(scripts) != 1 or len(programs) != 1:
        raise ValueError("Expected one SCADA source and compiled program")
    folder = scripts[0].parent
    if (folder.name.lower() != "scripts"
            or str(folder.parent / "project.spr").lower() not in {n.lower() for n in files}
            or programs[0].lower() != str(folder / "Compiled/program.exs").lower()
            or files[str(scripts[0])][1] != scripts_hash or files[programs[0]][1] != program_hash
            or not files[programs[0]][0]):
        raise ValueError("SCADA source or bytecode mismatch")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("folder", "archive", "unpacked"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--review", type=Path, required=True, help="Original counter review Scripts.ssc")
    parser.add_argument("--compiled", type=Path, required=True, help="Separately verified new review program.exs")
    args = parser.parse_args()
    files = verify_files(args.folder, args.archive, args.unpacked)
    expected = hashlib.sha256(patched_review(args.review.read_bytes())).hexdigest()
    verify_versions(files, expected, file_hash(args.compiled))
    print(json.dumps(dict(files=len(files), zipSHA256=file_hash(args.archive),
                          crcAndFileHashesMatch=True, scriptsSHA256=expected), indent=2))

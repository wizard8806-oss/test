"""Read the ten Phone21 review cases. Print private JSON lines, never extract or delete."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import stat
import zipfile
import zlib


LIST = Path(__file__).resolve().parents[1] / "docs/reports/phone21-review/recheck-c.csv"
IDS = tuple(f"C{number:02}" for number in range(1, 11))


def cases():
    with LIST.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if tuple(r["ID"] for r in rows) != IDS:
        raise ValueError("Unexpected review list")
    for row in rows:
        root = PureWindowsPath(row["Папка"])
        paired = row["ID"] in IDS[:7]
        parent = PureWindowsPath(r"C:\Users\user\Desktop" if paired else r"C:\Temp")
        if (root.parent != parent or root.name in ("", ".", "..") or row["Группа"] != "3"
                or row["Сопоставить с архивом"] != (str(root) + ".zip" if paired else "")):
            raise ValueError("Unexpected location for " + row["ID"])
    return rows


def checked_stat(path):
    info = path.lstat()
    if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode))):
        raise ValueError(f"Linked or special entry: {path}")
    return info


def stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink


def snapshot(root):
    # Do not use recursive glob: unreadable subdirectories must fail the case.
    items = {}
    pending = [root]
    while pending:
        folder = pending.pop()
        for path in folder.iterdir():
            info = checked_stat(path)
            if stat.S_ISDIR(info.st_mode):
                pending.append(path)
            else:
                items[path.relative_to(root).as_posix()] = stamp(info)
    if not items:
        raise ValueError("No files to compare")
    return items


def archive_files(archive):
    files, seen = {}, set()
    with zipfile.ZipFile(archive) as z:
        for entry in z.infolist():
            name = entry.filename.removesuffix("/")
            kind = stat.S_IFMT(entry.external_attr >> 16)
            if (entry.orig_filename != entry.filename or name.casefold() in seen
                    or "\\" in name or ":" in name or entry.flag_bits & 1
                    or kind not in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG)
                    or any(not s or s.endswith((" ", ".")) for s in name.split("/"))):
                raise ValueError(f"Ambiguous, encrypted or linked ZIP entry: {name}")
            seen.add(name.casefold())
            if entry.is_dir():
                if entry.file_size:
                    raise ValueError("ZIP directory contains data")
                continue
            with z.open(entry) as source:  # Reading to EOF also checks the ZIP CRC.
                files[name] = (entry.file_size, hashlib.file_digest(source, "sha256").hexdigest())
    return files


def inspect(root, archive=None):
    for part in reversed(root.parents):
        checked_stat(part)
    checked_stat(root)
    if archive is not None:
        if archive != root.with_name(root.name + ".zip"):
            raise ValueError("Expected sibling ZIP with the same name")
        before = stamp(checked_stat(archive))
    index = snapshot(root)
    files = {}
    for name, info in sorted(index.items()):
        with (root / name).open("rb") as source:
            if stamp(os.fstat(source.fileno())) != info:
                raise ValueError(f"File changed before reading: {name}")
            files[name] = (info[2], hashlib.file_digest(source, "sha256").hexdigest())
    result = dict(file_count=len(files), folder_bytes=sum(v[0] for v in files.values()),
                  hardlinks=[name for name, info in index.items() if info[-1] > 1],
                  files=files, status="inventory_only")
    if archive is not None:
        packed = archive_files(archive)
        if stamp(checked_stat(archive)) != before:
            raise ValueError("ZIP changed while reading")
        # Some kits include the folder itself at the top of the ZIP.
        prefix = root.name + "/"
        wrapped = bool(packed) and packed != files and all(k.startswith(prefix) for k in packed)
        if wrapped:
            packed = {k[len(prefix):]: v for k, v in packed.items()}
        result.update(zip_bytes=before[2], wrapper=prefix if wrapped else "",
                      only_folder=sorted(files.keys() - packed.keys()),
                      only_zip=sorted(packed.keys() - files.keys()),
                      changed=sorted(k for k in files.keys() & packed.keys() if files[k] != packed[k]),
                      status="file_content_equal" if files == packed else "different")
    if snapshot(root) != index:
        raise ValueError("Folder changed while reading")
    return result


def audit(row):
    archive = row["Сопоставить с архивом"]
    result = inspect(Path(row["Папка"]), Path(archive) if archive else None)
    result["inventory_counts_match"] = (
        result["file_count"] == int(row["Файлов в папке"])
        and result["folder_bytes"] == int(row["Байт в папке"])
        and (not archive or result["zip_bytes"] == int(row["Байт в архиве"])))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=IDS, action="append", help="Defaults to all cases")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Review the Windows files on the original PC")
    failed = False
    for row in cases():
        if args.case and row["ID"] not in args.case:
            continue
        try:
            result = audit(row)
        except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error) as exc:
            result = dict(status="incomplete", reason=str(exc))
            failed = True
        print(json.dumps(dict(id=row["ID"], **result)), flush=True)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())

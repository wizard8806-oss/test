"""Distinguish two local read failures in a staged copy of the verified TEST_RO."""
import argparse
import hashlib
from pathlib import Path

from patch_oshsky_scada_radio_reader import pack, parse_scripts

TEST_RO = "800e7dee5ed7ae3429d8182824a0976b45eba8714270d6921603749ce551627b"
UNKNOWN = "Нет обновления от сборщика радиодиагностики."
COPY_ERROR = "Не удалось скопировать radio.txt."
OPEN_ERROR = "Не удалось открыть radio-snapshot.txt."
BRANCHES = (
    (r"if not CopyFile('C:\ProgramData\Automatika\Station50008\radio.txt', "
     "GetUserFilesPath + 'radio-snapshot.txt', True) then", COPY_ERROR),
    ("if not TextFileOpen('radio-snapshot.txt', '', fomReset, fcpUTF8) then", OPEN_ERROR),
)


def label_errors(source, count):
    scripts = parse_scripts(source)
    matches = [i for i, row in enumerate(scripts) if row[1] == "StationRadioDiagnostics"]
    if len(scripts) != count or len(matches) != 1:
        raise ValueError("Unexpected script inventory")
    index = matches[0]
    script = scripts[index]
    lines = script[3]
    stripped = [line.strip() for line in lines]
    changed = lines.copy()
    if sum(line.count(UNKNOWN) for line in lines) != 2:
        raise ValueError("Expected two original radio messages")
    for condition, label in BRANCHES:
        if stripped.count(condition) != 1:
            raise ValueError("Unexpected file operation")
        i = stripped.index(condition)
        if stripped[i+1:i+5] != ["begin", f"RadioUnknown('{UNKNOWN}');", "Exit;", "end;"]:
            raise ValueError("Unexpected failure handling")
        changed[i+2] = lines[i+2].replace(UNKNOWN, label)

    old, new = pack(lines), pack(changed)
    if source.count(old) != 1 or new in source:
        raise ValueError("Ambiguous native script body")
    result = source.replace(old, new)
    scripts[index] = (*script[:3], changed)
    if parse_scripts(result) != scripts or result.replace(new, old) != source:
        raise ValueError("Unexpected script or metadata change")
    return result


def prepare(source):
    if hashlib.sha256(source).hexdigest() != TEST_RO:
        raise ValueError("Expected the 16 December read-only hint TEST_RO")
    return label_errors(source, 107)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("test_ro", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.suffix.lower() != ".ssc" or args.out.is_symlink():
        parser.error("Use a new .ssc staging file")
    result = prepare(args.test_ro.read_bytes())
    with args.out.open("xb") as stream:
        stream.write(result)
    if args.out.read_bytes() != result:
        raise ValueError("Saved script file differs")
    print(hashlib.sha256(result).hexdigest())


if __name__ == "__main__":
    main()

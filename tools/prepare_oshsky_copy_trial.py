"""Export one text module for Delay_OFFLINE from the stopped TEST_RO of cc7d5ce."""
import argparse
import hashlib
from pathlib import Path

from patch_oshsky_scada_radio_reader import parse_scripts
from prepare_oshsky_diagnostics import VIEW
from prepare_oshsky_radio_labels import BRANCHES

TEST_RO = "d1d7ed7f4ac4786df6964b348acad4c278d9ab68b9d6220c6e96e5e08498af11"
TRIAL = VIEW.with_name("RadioCopyTrial.pas")


def render_trial(source, count):
    rows = parse_scripts(source)
    modules = [r[3] for r in rows if r[1] == "StationRadioDiagnostics"]
    if len(rows) != count or len(modules) != 1:
        raise ValueError("Unexpected script inventory")
    lines = modules[0]
    head = "procedure StationRadioUpdate;"
    if lines[:3] != ["interface", head, "implementation"] or lines.count(head) != 2:
        raise ValueError("Unexpected reader interface")
    lines[1:2] = [
        "procedure RadioTrialTick(AllowRetry: Boolean);",
        "function RadioTrialDelay(AID: Cardinal; ATag: Integer): Boolean;",
        "procedure RadioTrialCancel;",
    ]

    def index(marker):
        matches = [i for i, line in enumerate(lines) if line.strip() == marker]
        if len(matches) != 1:
            raise ValueError(f"Unexpected reader at {marker}")
        return matches[0]

    at = index(head)
    lines[at] = "procedure RadioTrialReadOnce(var CopyFailed: Boolean);"
    start = lines.index("begin", at)
    lines.insert(start + 1, "  CopyFailed := False;")
    copy = index(BRANCHES[0][0])
    opened = index(BRANCHES[1][0])
    if [s.strip() for s in lines[copy+1:opened]] != [
            "begin", f"RadioUnknown('{BRANCHES[0][1]}');",
            "OdRadioState.Text := 'Сбой копирования';", "Exit;", "end;"]:
        raise ValueError("Unexpected CopyFile failure path")
    lines[copy] = ("  if not CopyFile(GetUserFilesPath + 'radio.txt', "
                   "GetUserFilesPath + 'radio-snapshot.txt', True) then")
    lines.insert(copy + 2, "    CopyFailed := True;")
    at = index("initialization")
    lines[at:at] = TRIAL.read_text(encoding="utf-8").splitlines()
    lines.insert(index("finalization") + 1, "  RadioTrialCancel;")
    body = "\n".join(lines).replace("radio.txt", "trial-radio.txt").replace(
        "radio-snapshot.txt", "trial-radio-snapshot.txt")
    if ("\\" in body or "StationRadioUpdate" in body
            or body.count("CopyFile(") != 1 or body.count("TextFileOpen(") != 1):
        raise ValueError("Unexpected path or file access")
    return body + "\n"


def export_trial(source, output):
    if (output.suffix.lower() != ".pas" or output.is_symlink()
            or source.resolve().parent.parent in output.resolve().parents):
        raise ValueError("Use a new .pas outside the source project")
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != TEST_RO:
        raise ValueError("Expected oshsky_diagnostics_TEST_RO from cc7d5ce")
    text = render_trial(data, 108).encode("utf-8-sig")
    with output.open("xb") as stream:
        stream.write(text)
    if output.read_bytes() != text:
        raise ValueError("Export verification failed")
    return hashlib.sha256(text).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Original stopped TEST_RO Scripts.ssc")
    parser.add_argument("--out", required=True, type=Path, help="New file outside the project")
    args = parser.parse_args()
    print(export_trial(args.source, args.out))

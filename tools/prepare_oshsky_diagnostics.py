"""Stage the six modem fields in a new Scripts.ssc for the 16 December TEST_RO."""
import argparse
import hashlib
from pathlib import Path

from patch_oshsky_scada_radio_reader import pack, parse_scripts
from prepare_oshsky_radio_labels import COPY_ERROR, OPEN_ERROR

READER = "e99d86147d5af4f451e764321cbf9bdd0a2219feb75bd744ed0470e1ee322de2"
VIEW = Path(__file__).resolve().parents[1] / "assets/scada/oshsky-diagnostics-20261216/RadioView.pas"


def bind_fields(source, count):
    rows = parse_scripts(source)
    indexes = [i for i, r in enumerate(rows) if r[1] == "StationRadioDiagnostics"]
    if len(rows) != count or len(indexes) != 1:
        raise ValueError("Unexpected script inventory")
    i = indexes[0]
    lines = rows[i][3]
    changed = lines.copy()

    def locate(marker):
        matches = [j for j, line in enumerate(changed) if line.strip() == marker]
        if len(matches) != 1:
            raise ValueError(f"Unexpected reader at {marker}")
        return matches[0]

    if any("OdShowRadio" in s for s in lines):
        raise ValueError("Modem fields already present")
    at = locate("procedure RadioUnknown(const Reason: string);")
    changed[at:at] = VIEW.read_text(encoding="utf-8").splitlines()
    changed.insert(locate("DiagRadioNote.Text := Reason;") + 1, "  OdClearRadio;")
    for reason, label in [(COPY_ERROR, "Сбой копирования"), (OPEN_ERROR, "Сбой открытия")]:
        at = locate(f"RadioUnknown('{reason}');")
        if changed[at + 1].strip() != "Exit;":
            raise ValueError("Unexpected file error exit")
        changed.insert(at + 1, f"    OdRadioState.Text := '{label}';")

    # Invalid, future or unordered timestamps are not evidence of a slow probe.
    stale = "RadioUnknown(Source + ': нет свежего подтверждения показаний модема.');"
    at = locate(f"begin {stale} Exit; end;")
    changed[at:at + 1] = [
        "  begin", "    " + stale,
        "    if (Sampled > 0) and (Sampled <= RadioPublishedUnix) and (Age > 15) then",
        "      OdRadioState.Text := 'Проба устарела';",
        "    Exit;", "  end;",
    ]
    at = locate("DiagRadioNote.Text := 'Источник: ' + Source + '. Успешный опрос: ' + IntToStr(Age) + ' с назад.';")
    changed.insert(at + 1, "  OdShowRadio(Age, Signal, Rat, Millivolts, Net);")

    before, after = pack(lines), pack(changed)
    if source.count(before) != 1 or after in source:
        raise ValueError("Ambiguous radio module")
    result = source.replace(before, after)
    rows[i] = (*rows[i][:3], changed)
    if parse_scripts(result) != rows or result.replace(after, before) != source:
        raise ValueError("Other script or metadata changes")
    return result


def prepare(source):
    if hashlib.sha256(source).hexdigest() != READER:
        raise ValueError("Expected the stopped oshsky_reader_TEST_RO from 16 December")
    return bind_fields(source, 107)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Original TEST_RO Scripts.ssc")
    parser.add_argument("--out", required=True, type=Path, help="New .ssc file outside the source project")
    args = parser.parse_args()
    if (args.out.suffix.lower() != ".ssc" or args.out.is_symlink()
            or args.source.resolve().parent.parent in args.out.resolve().parents):
        parser.error("Select a separate staging folder outside the source project")
    data = prepare(args.source.read_bytes())
    with args.out.open("xb") as stream:
        stream.write(data)
    if args.out.read_bytes() != data:
        raise ValueError("Output verification failed")
    print(hashlib.sha256(data).hexdigest())

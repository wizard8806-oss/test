"""Stage modem fields or short failure captions for a verified 16 December TEST_RO."""
import argparse
import hashlib
from pathlib import Path

from patch_oshsky_scada_radio_reader import pack, parse_scripts
from prepare_oshsky_radio_labels import COPY_ERROR, OPEN_ERROR

READER = "e99d86147d5af4f451e764321cbf9bdd0a2219feb75bd744ed0470e1ee322de2"
DIAGNOSTICS = "fef219a1ad29e04b28eae1f27a6310959bbd1a0baf15db89805df25bf54fade2"
VIEW = Path(__file__).resolve().parents[1] / "assets/scada/oshsky-diagnostics-20261216/RadioView.pas"


def _edit_reader(source, count, edit):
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

    edit(changed, locate)
    before, after = pack(lines), pack(changed)
    if source.count(before) != 1 or after in source:
        raise ValueError("Ambiguous radio module")
    result = source.replace(before, after)
    rows[i] = (*rows[i][:3], changed)
    if parse_scripts(result) != rows or result.replace(after, before) != source:
        raise ValueError("Other script or metadata changes")
    return result


def _add_fields(changed, locate):
    if any("OdShowRadio" in s for s in changed):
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


def _add_causes(changed, locate):
    # RadioUnknown clears all readings, including the short caption. Update it
    # only afterwards. The long note retains the last result of a stale file.
    locate("OdClearRadio;")
    at = locate("RadioUnknown(Source + ': ' + Reason);")
    if changed[at + 1].strip() != "Exit;":
        raise ValueError("Unexpected Service error exit")
    changed[at + 1:at + 1] = [
        "    if PulseAge > 20 then OdRadioState.Text := 'Нет обновлений'",
        "    else",
        "      case State of",
        "        1: OdRadioState.Text := 'Нет доступа';",
        "        2: OdRadioState.Text := 'Нет ответа';",
        "        3: OdRadioState.Text := 'Ошибка ответа';",
        "        4: OdRadioState.Text := 'Порт недоступен';",
        "        5: OdRadioState.Text := 'Опрос остановлен';",
        "      end;",
    ]
    expired = "RadioUnknown(Source + ': сборщик не обновляет данные более 20 с.');"
    at = locate(f"begin {expired} Exit; end;")
    if changed[at - 1].strip() != "if (PulseAge > 20) then":
        raise ValueError("Unexpected publication age check")
    changed[at:at + 1] = [
        "  begin", "    " + expired, "    OdRadioState.Text := 'Нет обновлений';",
        "    Exit;", "  end;",
    ]


def bind_fields(source, count):
    return _edit_reader(source, count, _add_fields)


def add_causes(source, count):
    return _edit_reader(source, count, _add_causes)


def prepare(source, *, causes=False):
    if causes:
        if hashlib.sha256(source).hexdigest() != DIAGNOSTICS:
            raise ValueError("Expected oshsky_diagnostics_TEST_RO from ebb8482")
        return add_causes(source, 108)
    if hashlib.sha256(source).hexdigest() != READER:
        raise ValueError("Expected the stopped oshsky_reader_TEST_RO from 16 December")
    return bind_fields(source, 107)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Original TEST_RO Scripts.ssc")
    parser.add_argument("--causes", action="store_true", help="Only clarify modem captions on ebb8482")
    parser.add_argument("--out", required=True, type=Path, help="New .ssc file outside the source project")
    args = parser.parse_args()
    if (args.out.suffix.lower() != ".ssc" or args.out.is_symlink()
            or args.source.resolve().parent.parent in args.out.resolve().parents):
        parser.error("Select a separate staging folder outside the source project")
    data = prepare(args.source.read_bytes(), causes=args.causes)
    with args.out.open("xb") as stream:
        stream.write(data)
    if args.out.read_bytes() != data:
        raise ValueError("Output verification failed")
    print(hashlib.sha256(data).hexdigest())

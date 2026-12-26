"""Build a distinct offline SK-102CE project from the owner's saved r1l."""
import argparse
import hashlib
from pathlib import Path
import re

from audit_oshsky_r1m import SKM, checked
from build_oshsky_selective_hmi import macro_mirrors, qs, record, word
from build_oshsky_sound_transfer import address
from prepare_telemetry_hmi_r19 import replace_records
from skm_alarm_catalog import validate_alarm_catalog
from skm_project_header import read_project_header
from verify_oshsky_manual_panel import CAPTIONS, panel
from verify_oshsky_reset_hmi_words import verify as verify_transfers

HELPER = (Path(__file__).resolve().parents[1] /
          "assets/hmi/oshsky-cascade-r3/oshsky_manual_reasons.c")
# Native Batch sizes are bytes, even for a single unsigned WORD.
BATCHES = (("OshManState", 2380, 8), ("OshManRole", 2320, 8),
           ("OshManChannel", 2350, 2), ("OshManAck", 2394, 8),
           ("OshManStop", 3214, 4))
TITLE = "Режим задаёт переключатель шкафа. Под номером насоса — состояние или причина запрета пуска."
# Number zero is also the local-word startup value. Never show permission on boot.
EXTRA = (
    ("NO_DATA", "Нет свежих данных ПЛК"),
    ("NO_CHANNEL", "Нет ручного канала ПЛК"),
    ("SELECTOR", "Ошибка переключателя"),
    ("NEUTRAL", "Режим не выбран"),
    ("AUTO", "Выбран режим АВТО"),
    ("ESTOP", "Аварийный стоп"),
    ("DRY", "Защита от сухого хода"),
    ("PHASE", "Защита по фазам"),
    ("PRESSURE", "Высокое давление"),
    ("NOT_ARMED", "ПЛК не разрешил РУЧ"),
    ("RESET", "Идёт сброс ПЧ"),
    ("HELD", "Запрет ПЧ, код неизвестен"),
    ("FAULT", "Авария ПЧ"),
    ("HELD_ZERO", "Код ПЧ 0, запрет сохранён"),
    ("MODE_LOCK", "Запрет смены режима ПЧ"),
    ("COMMON_STOP", "Общий сигнал СТОП"),
    ("PUMP_STOP", "Сигнал СТОП насоса"),
    ("POSSIBLE_STOP", "Возможен сигнал СТОП"),
    ("UPDATING", "Обновление данных"),
    ("UNKNOWN", "Причина не передана"),
)
LABELS = (EXTRA[0][1],) + CAPTIONS[1:] + tuple(text for _, text in EXTRA[1:])


def macro_source(old):
    code = old[4:].decode("utf-16-be")
    start, call = "void Macro_main(IN *p)", "    OshNativeFault(p);"
    if code.count(start) != 1 or code.count(call) != 1:
        raise ValueError("Unexpected native macro")
    defines = "".join(f"#define MR_{key} {LABELS.index(text)}u\n" for key, text in EXTRA)
    helper = defines + HELPER.read_text(encoding="utf-8").rstrip() + "\n\n"
    code = code.replace(start, helper.replace("\n", "\r\n") + start)
    return qs(code.replace(call, call + "\r\n    OshManualDisplay(p);"))


def alias_edits(raw):
    """Keep the original inputs in order, then read-only batches, then BootAck."""
    kind = "Batch 16-Bit Unsigned Int"
    count = raw.index(qs("AlarmWords") + qs(kind)) - 4
    insert = raw.index(qs("BootAck") + qs("16-Bit Unsigned Int"))
    at = raw.index("AlarmWords#".encode("utf-16-be")) - 4
    packed = raw[at:at+4+int.from_bytes(raw[at:at+4], "big")]
    text = packed[4:].decode("utf-16-be")
    marker = "BootAck#16-Bit Unsigned Int"
    if raw[count:count+4] != word(10) or text.count(marker) != 1:
        raise ValueError("Unexpected native variable table")
    rows, entries = b"", ""
    for name, reg, size in BATCHES:
        rows += qs(name) + qs(kind) + qs(str(size)) + qs("R") + address("R", reg) + bytes(4)
        entries += f"{name}#{kind}#{size}#R#R#{reg}#0:Fatek FB Series:6#1#"
    return [(count, word(10), word(10+len(BATCHES))), (insert, b"", rows),
            (at, packed, qs(text.replace(marker, entries + marker)))]


def local_status_edit(raw, page, name, number, original, labels):
    """Redirect one native multi-state line to a read-only local display word."""
    at, obj, a, z, v = record(raw, page, name)
    count = len(original)
    text_start = 81 + 7*count
    if (len(v) != text_start + 15*count or v[24] != str(count)
            or v[text_start+1::3] != [s for s in original for _ in range(5)]
            or obj[:a].count(qs(original[0])) != 1 or v[10] != v[23]):
        raise ValueError(f"Unexpected native state display {name}")
    fields = v[:80]
    fields[10] = fields[23] = f"LW{number}#0#1#100#{number}#LW#1#"
    fields[22], fields[24] = f"LW{number}", str(len(labels))
    # Reuse original palette, state flags and all five typeface slots.
    split = 80 + 4*count
    for k in range(len(labels)):
        j = 80 + 4*min(k, count-1)
        fields.extend(v[j:j+4])
    fields.append(v[split])
    for k in range(len(labels)):
        j = split + 1 + 3*min(k, count-1)
        fields.extend(v[j:j+3])
    for k, label in enumerate(labels):
        j = text_start + 15*min(k, count-1)
        group = v[j:j+15]
        group[1::3] = [label] * 5
        fields.extend(group)
    header = obj[:a].replace(qs(original[0]), qs(labels[0]))
    return at, obj, header + word(len(fields)) + b"".join(map(qs, fields)) + obj[z:]


def status_edit(raw, i):
    return local_status_edit(raw, 7, f"MD{9012+28*i}", 54600+i, CAPTIONS, LABELS)


def build(raw):
    if hashlib.sha256(raw).hexdigest() != SKM:
        raise ValueError("Expected original saved Oshsky r1l")
    if any(str(n).encode("utf-16-be") in raw for n in range(54600, 54604)):
        raise ValueError("New display words already referenced")
    old, _ = macro_mirrors(raw)
    macro = macro_source(old)
    edits = [(m.start(), old, macro) for m in re.finditer(re.escape(old), raw)]
    edits += alias_edits(raw)
    at, obj, _, _, fields = record(raw, 7, "Text9006")
    if obj.count(qs(fields[39])) != 7 or not fields[39].startswith("Переключатель шкафа: РУЧНОЙ."):
        raise ValueError("Unexpected manual instruction")
    edits.append((at, obj, obj.replace(qs(fields[39]), qs(TITLE))))
    for i in range(4):
        edits.append(status_edit(raw, i))
    # replace_records relocates every section pointer and proves an exact inverse.
    out = replace_records(raw, edits)
    if (read_project_header(out) != read_project_header(raw)
            or macro_mirrors(out) != [macro, macro]
            or verify_transfers(out) != verify_transfers(raw)
            or validate_alarm_catalog(raw)["names"] != validate_alarm_catalog(out)["names"]
            or qs(CAPTIONS[0]) in out):
        raise ValueError("Inconsistent panel sections")
    for i in range(4):
        panel(raw, i)
        v = record(out, 7, f"MD{9012+28*i}")[-1]
        if (v[22] != f"LW{54600+i}" or v[24] != str(len(LABELS))
                or v[82+7*len(LABELS)::3] != [label for label in LABELS for _ in range(5)]):
            raise ValueError("Manual caption round trip failed")
    return out


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    result = build(checked(args.source, SKM))
    with args.output.open("xb") as f:
        f.write(result)
    if args.output.read_bytes() != result:
        raise SystemExit("Output differs")
    print(len(result), hashlib.sha256(result).hexdigest())

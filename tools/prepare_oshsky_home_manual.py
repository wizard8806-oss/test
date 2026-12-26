"""Build a separate offline SKM with manual reasons on the four home cards."""
import argparse
import hashlib
from pathlib import Path
import re

from audit_oshsky_r1m import checked
from build_oshsky_selective_hmi import macro_mirrors, qs, record
from prepare_oshsky_manual_reasons import LABELS, local_status_edit
from prepare_telemetry_hmi_r19 import replace_records
from skm_alarm_catalog import validate_alarm_catalog
from skm_project_header import read_project_header
from verify_oshsky_reset_hmi_words import verify as verify_transfers


SOURCE = "00c68cb4b2de22b8ee1c8886fdb199570fd899ced999bd3e7c409359b1a5fc76"
HELPER = Path(__file__).resolve().parents[1] / "assets/hmi/oshsky-cascade-r3/oshsky_home_manual.c"
ROLES = ("Исключён из AUTO", "Нет READY", "Нет связи", "Ошибка обмена", "Доступен",
         "Подготовка роли", "Ведущий готов", "Команда RUN выдана", "Ожидание режима", "Только ведомый")
# State 6 is sampled independently of the physical Start button. Keep this
# informational. State 7 is a command, actual rotation has its own indicator.
SHORT = {1: "Задание вне 10–50 Гц", 4: "Режим не подтверждён", 5: "Нет подтверждения Гц",
         6: "Задание подтверждено", 7: ROLES[7], 8: "Сбой подготовки ПЧ",
         19: "Запрет ПЧ, код неясен", 21: "Код 0, запрет сохранён",
         25: "Возможен СТОП", 27: "Причина неизвестна"}
RUN_STATES = (("ZERO", "RUN выдан, факт 0 Гц"),
              ("NO_ACK", "RUN без подтв. задания"),
              ("NO_DATA", "RUN выдан, Гц неизвестны"))
HOME = tuple(SHORT.get(i, s) for i, s in enumerate(LABELS)) + ROLES + tuple(s for _, s in RUN_STATES)


def augment(old):
    src = old[4:].decode("utf-16-be")
    entry = "void Macro_main(IN *p)"
    call = "    OshManualDisplay(p);"
    if src.count(entry) != 1 or src.count(call) != 1 or len(LABELS) != 28:
        raise ValueError("Unrecognized manual diagnosis")
    extra = f"#define OSH_ROLE_BASE {len(LABELS)}u\n"
    for name, text in RUN_STATES:
        extra += f"#define OSH_RUN_{name} {HOME.index(text)}u\n"
    extra += HELPER.read_text(encoding="utf-8")
    src = src.replace(entry, extra.replace("\n", "\r\n") + "\r\n" + entry)
    return qs(src.replace(call, call + "\r\n    OshHomeManual(p);"))


def build(raw):
    if hashlib.sha256(raw).hexdigest() != SOURCE:
        raise ValueError("Expected the verified Manual Reasons source")
    if any(str(n).encode("utf-16-be") in raw for n in range(54604, 54608)):
        raise ValueError("Home display words already referenced")
    old, mirror = macro_mirrors(raw)
    if old != mirror or raw.count(old) != 2:
        raise ValueError("C macro copies differ")
    macro = augment(old)
    changes = [(m.start(), old, macro) for m in re.finditer(re.escape(old), raw)]
    for i in range(4):
        name = f"MD{40056+33*i}"
        if record(raw, 1, name)[-1][22] != f"R{2320+i}":
            raise ValueError("Unexpected role binding")
        changes.append(local_status_edit(raw, 1, name, 54604+i, ROLES, HOME))
    out = replace_records(raw, changes)
    if (read_project_header(out) != read_project_header(raw)
            or macro_mirrors(out) != [macro, macro]
            or verify_transfers(out) != verify_transfers(raw)
            or validate_alarm_catalog(raw)["names"] != validate_alarm_catalog(out)["names"]):
        raise ValueError("Unexpected changes outside display")
    for i in range(4):
        v = record(out, 1, f"MD{40056+33*i}")[-1]
        if (v[22] != f"LW{54604+i}" or v[24] != str(len(HOME))
                or v[82+7*len(HOME)::3] != [s for s in HOME for _ in range(5)]):
            raise ValueError("Home caption round trip failed")
    return out


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    result = build(checked(args.source, SOURCE))
    with args.output.open("xb") as f:
        f.write(result)
    if args.output.read_bytes() != result:
        raise SystemExit("Output differs")
    print(len(result), hashlib.sha256(result).hexdigest())

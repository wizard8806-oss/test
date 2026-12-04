"""Build from the verified physical r1h project without modifying its PLC transfers."""
import hashlib
from pathlib import Path
import re

from build_native_merge_r16 import macro_mirrors
from build_oshsky_selective_hmi import qs, record, word
from prepare_telemetry_hmi_r19 import replace_records

ROOT = Path(__file__).resolve().parents[1]
SOURCE_SHA = "1bd2d18fd37e4bd86383964b94028a0f65fa90a4463911dc57c2d5080dbcfaaf"


def build(raw):
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA:
        raise ValueError("Expected native r1h")
    original, mirror = macro_mirrors(raw)
    assert original == mirror and raw.count(original) == 2
    source = original[4:].decode("utf-16-be").replace("\r", "")
    start = source.index("static void OshSelectiveReset(")
    end = source.index("\n}", start) + 2
    fn = (ROOT / "assets/hmi/oshsky-cascade-r3/oshsky_one_click_reset.c").read_text("utf-8")
    updated = qs((source[:start] + fn.rstrip() + source[end:]).replace("\n", "\r\n"))
    changes = [(m.start(), original, updated) for m in re.finditer(re.escape(original), raw)]
    at, obj, *_ = record(raw, 24, "BB64814")
    changes.append((at, obj, b""))
    prefix = qs("Screen24") + b"\xff"*4
    at = raw.index(prefix) + len(prefix)
    count = raw[at:at+4]
    changes.append((at, count, word(int.from_bytes(count, "big") - 1)))
    captions = {"Ожидается подтверждение": "Запрос принят",
                "Подтвердите сверку без команды ПЧ": "Сверка состояния ПЧ",
                "Подтверждение отправлено, ожидание ПЛК": "Сброс запрошен, ожидание ПЛК",
                "Адресный сброс — выберите ПЧ": "Адресный сброс аварии ПЧ"}
    for pump in range(1, 5):
        captions[f"Выбрать ПЧ {pump}"] = f"Reset ПЧ {pump}"
    for old, new in captions.items():
        marker = qs(old)
        for match in re.finditer(re.escape(marker), raw):
            changes.append((match.start(), marker, qs(new)))
    result = replace_records(raw, changes)
    assert tuple(macro_mirrors(result)) == (updated, updated)
    return result

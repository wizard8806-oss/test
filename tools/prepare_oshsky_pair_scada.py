"""Prepare a private offline copy of the saved 2.6.15 station, never install it."""

import argparse
from dataclasses import replace
import json
import math
from pathlib import Path
import re
import struct
import stat

from build_native_operator_console_01 import Builder, ROOT, string, U32, I64, BG, PANEL, MUTED, TEXT, ACCENT
from build_native_operator_console_01 import FONT_REGULAR18
from build_oshsky_remote_scada import BUTTONS
from build_oshsky_selective_scada import with_reset_operator_access
from prepare_oshsky_pair_opc import BENCH as BUS, MANUAL, VERSION_TAGS, PROFILE, manual_profile
from patch_oshsky_scada_radio_reader import pack, parse_scripts
from prepare_oshsky_station_display import MEMBERSHIP
from prepare_oshsky_trends import Layout, Trends, SOURCES, encoded, require, resolve

SITE = 'Кут "Ошский"'
BENCH = "Контрольный стенд"
GROUP = "BenchPressureAndHz"
PREFIX = BUS + ".Device1."
ITEMS = (
    "MapVersion",
    "PlcSchemaVersion",
    "PlcAliveCounter",
    "StationMode",
    "PressureSourceOK",
    "PressureSource",
    "PressurePV_x100",
    "PressureSP_x100",
    "PumpRunOutputMask",
    "RemoteVersion",
    "RemoteAliveCounter",
    "RemotePhase",
    "RemoteAction",
    "RemoteReason",
    "RemoteSource",
    "RemoteTicket",
    "RemotePrepare",
    "RemoteConfirm",
    "PressureSP_Command",
    "SpFeedbackVersion",
    "SpConfirmedDrive",
    "SpConfirmed_x100",
    "SpApplyPhase",
    "SpApplyError",
    "SpApplyDetail",
    "SpApplyFlags",
    *(f"Vfd{i}FreqRaw" for i in range(1, 5)),
    *(f"Vfd{i}FreqState" for i in range(1, 5)),
    *(f"Pump{i}RunMinutes" for i in range(1, 5)),
    *MANUAL,
    *VERSION_TAGS,
)
SCRIPT = ROOT / "assets/scada/oshsky-ux-r4/BenchObservation.pas"
BENCH_GLOBALS = """var
  BenchPrimed: Boolean;
  BenchSteps: Integer;
  BenchLast: Int64;
  BenchTick, BenchMoved: Double;
"""
MODE = """function CabinetModeName(Fresh: Boolean; Value: Int64): string;
begin
  Result:='Нет данных';
  if (not Fresh) or (Value<0) then Exit;
  case Value of
    0: Result:='Не выбран';
    10,11,12: Result:='Автоматический';
    20,21,22: Result:='Ручной';
    90: Result:='Ошибка селектора';
    else Result:='Неизвестен';
  end;
end;"""


def bench_code():
    pumps = []
    for i in range(1, 5):
        pumps.append(f"""      {i}: begin
        BenchHz{i}.Text:=Hz; BenchHours{i}.Text:=Minutes; BenchRun{i}.Text:=Run;
        if HzGood then BenchTrendVfd{i}FreqHz.Value:=F/10.0;
        BenchTrendVfd{i}FreqHz.Archiving:=HzGood;
      end;""")
    return SCRIPT.read_text("utf8").replace("__BENCH_PUMPS__", "\n".join(pumps))


def controls():
    clicks = {
        "Bench" + name: f"BenchOshRemotePrepare({action},GetClientName,GetUserName,GetUserID);"
        for name, _, action in BUTTONS
    }
    clicks["BenchRemoteConfirmButton"] = "BenchOshRemoteConfirm(GetClientName,GetUserName,GetUserID);"
    for key, action in [("Minus", -10), ("Plus", 10), ("Cancel", 0), ("Apply", 1)]:
        clicks["BenchSp" + key] = f"BenchAdjust({action},GetClientName,GetUserName,GetUserID);"
    return clicks


def inputs():
    return {
        name: f"BenchEditFrequency({i},BenchHzDraft{i}.AsStr,GetClientName,GetUserName,GetUserID);"
        for i, name in enumerate(ENTRY, 1)
    }


def control_code():
    """Namespace a copy of the reviewed ticket protocol. Never rewrite tag literals."""
    remote = SCRIPT.with_name("OshskyRemoteControl.pas").read_text("utf8")
    remote = remote.replace("Ошский.", BENCH + ".").replace(
        "Фактический RUN показан в карточках", "Проверьте частоту ПЧ"
    )
    remote = remote.replace(" MANUAL", " в ручном режиме").replace(" AUTO", " в АВТО")
    remote = remote.replace("ProcessItemPrefix+Item", "'" + PREFIX + "'+Item")
    remote = remote.replace("ProcessWord(", "BenchRead(")
    remote = replace_once(
        remote,
        r"^  RouteFreshStep\(True,Heart,SpControlSeconds,Route,Age\);\n  if Route<>1 then Exit;",
        "  if not BenchFresh then Exit;",
    )
    remote = remote.replace("; Route, Age: Integer;", ";")
    # Only change Pascal identifiers outside quoted literals.
    remote = re.sub(
        r"'(?:''|[^'])*'|\b(?:Osh)?Remote\w*\b",
        lambda m: m[0] if m[0].startswith("'") else "Bench" + m[0],
        remote,
    )
    remote = remote.replace(
        "if not BenchRemoteCodeValid(Action) then Exit;",
        """if not BenchRemoteCodeValid(Action) then Exit;
  if (Action>=11) and (Action<=14) then
    if BenchHzPending[Action-10] then
    begin BenchRemoteTell(Client,'Дождитесь чтения задания ПЧ'); Exit; end;
  if (BenchSpOwner<>'') and ((Action=1) or ((Action>=11) and (Action<=14))) then
    begin BenchRemoteTell(Client,'Отмените черновик уставки стенда'); Exit; end;""",
    )
    sp = SCRIPT.with_name("BenchSetpoint.pas").read_text("utf8")
    declarations, logic = remote.split("function BenchRemoteCodeValid(", 1)
    sp_globals, draft = sp.split("procedure BenchCancelDraft;", 1)
    code = "function BenchRemoteCodeValid(" + logic + "\nprocedure BenchCancelDraft;" + draft
    require(
        code.count(".Value:=") == 2
        and code.count("'" + PREFIX + "'+Item") == 2
        and code.count("'" + PREFIX + "PressureSP_Command'") == 2
        and "codex" not in code.casefold()
        and "ProcessItemPrefix" not in code
        and "ProcessWord(" not in code
        and "RouteFreshStep" not in code
        and "if not BenchFresh then Exit" in code,
        "Проверить изоляцию команд стенда",
    )
    globals_hz, hz = (
        SCRIPT.with_name("BenchFrequency.pas").read_text("utf8").split("function BenchParseHz(", 1)
    )
    require(
        "codex" not in hz.casefold()
        and "ProcessItemPrefix" not in hz
        and hz.count("V.Value:=") == 1
        and "Name:='" + PREFIX + "'+Tag;" in hz,
        "Проверить изоляцию частоты",
    )
    declarations = BENCH_GLOBALS + declarations[4:] + sp_globals[4:] + globals_hz[4:]
    return declarations, code + "\nfunction BenchParseHz(" + hz


def only(records, key, value):
    hits = [r for r in records if r[key] == value]
    require(len(hits) == 1, "Нужна одна запись " + value)
    return hits[0]


ENTRY = tuple(f"BenchHzEntry{i}" for i in range(1, 5))
DRAFT = tuple(f"BenchHzDraft{i}" for i in range(1, 5))
OPERATOR = struct.pack("<BIqB", 3, 1, 0, 0)


def local_input():
    """Local UTF-16 string, no OPC address, no archive, no conversion or event."""
    empty = string("", True)
    # Internal strings in the 2.6.15 sample retain four default server labels.
    # The address is empty, Outer is false and the server ID is -1.
    labels = ("Noname server", "Noname caption", "Noname computer", "Noname ClsID")
    return (
        empty
        + struct.pack("<bIBIBfII", -1, 12, 0, 0, 0, 0, 0, 0xFFFFFFFF)
        + empty
        + struct.pack("<BIBf", 0, 0xFFFFFFFF, 0, 0)
        + empty
        + struct.pack("<BBddBBq", 0, 0, 0, 0, 0, 1, -1)
        + b"".join(string(s, True) for s in labels)
        + struct.pack("<Iddddqqqq", 0, 100, 90, 10, 0, -1, -1, -1, -1)
        + string("0.##", True)
        + struct.pack("<bBdd", 0, 0, 0, 100)
    )


def field_record(seed, variable, done):
    """2.6.15 TM_Field. Only OnDoneInput has an event. Text editing is local."""
    header = 6 + struct.unpack_from("<I", seed, 2)[0]
    common = bytearray(seed[header : header + 141])
    common[29:31] = b"\x01\x01"
    struct.pack_into("<q", common, 111, variable)
    common[62:67] = OPERATOR
    require(common[76:116] == b"\xff" * 40, "Неожиданный обработчик ввода")
    # Calibrated on fldDoubleLog and fldRecordNumber. Confirmation is off.
    tail = struct.pack("<BBBIBBBIBIBBBBB", 0, 0, 0, PANEL, 255, 0, 0, TEXT, 0, PANEL, 0, 0, 0, 1, 2)
    return b"\x05\x00" + seed[2:header] + common + string("—", True) + tail + I64(done)


def field_info(data, name):
    key = b"\x05\x00" + string(name)
    require(data.count(key) == 1, "Проверить поле " + name)
    body = data.index(key) + len(key)
    require(
        data[body + 62 : body + 76] == OPERATOR and data[body + 76 : body + 116] == b"\xff" * 40,
        "Проверить доступ поля " + name,
    )
    trailer = body + 150 + len(string("—", True))
    require(data[trailer + 20 : trailer + 24] == bytes([0, 0, 1, 2]), "Проверить ввод по Enter")
    return struct.unpack_from("<q", data, body + 120)[0], struct.unpack_from("<q", data, trailer + 24)[0]


def draft_ids(svr):
    records = Layout(svr).run().records
    result = {}
    for key, field in zip(DRAFT, ENTRY, strict=True):
        v = only(records, "name", key)
        require(v["type"] == 12 and not v["external"] and not v["address"], "Ввод должен быть локальным")
        result[field] = v["id"]
    return result


def variables(raw, *, view_only=False):
    """Add bench bindings, independent history and four local entry buffers."""
    src = Layout(raw).run().records
    keys = tuple(
        k
        for k in ITEMS
        if not view_only
        or (k not in VERSION_TAGS and not k.startswith(("Remote", "Sp")) and k != "PressureSP_Command")
    )
    items = [
        only(src, "address", "codex.Device1." + ("PlcSchemaVersion" if k in VERSION_TAGS else k))
        for k in keys
    ]
    trends = [only(src, "name", k) for k in SOURCES]
    require(len({v["id"] for v in src}) == len(src), "Повтор идентификатора переменной")
    for v in items:
        require(
            v["external"] == 1 and v["bit"] == -1 and v["type"] == 7 and not v["offset"] and not v["scaling"],
            "Неизвестный тип показания",
        )
    for v in trends:
        require(not v["external"] and not v["offset"] and not v["scaling"], "Нужен локальный тренд")
    (ident,) = struct.unpack_from("<q", raw)
    size = len(items) + len(trends) + len(DRAFT)
    require(
        ident >= 0 and not {v["id"] for v in src}.intersection(range(ident, ident + size)),
        "Повтор номера переменной",
    )
    used = {v["name"].casefold() for v in src}
    require(
        not any(v["address"].casefold().startswith(PREFIX.casefold()) for v in src),
        "Привязки стенда уже существуют",
    )
    # The saved project has a last flat group starting with MapVersion.
    first = items[0]["start"]
    (count,) = struct.unpack_from("<I", raw, first - 4)
    end = src[-1]["end"]
    require(
        sum(v["start"] >= first for v in src) == count and raw[end:] == bytes(4),
        "Неизвестная структура группы переменных",
    )
    uid = max(struct.unpack_from("<I", raw, v["body"])[0] for v in src)
    added = bytearray()
    for i, (key, v) in enumerate(zip((*keys, *SOURCES), items + trends, strict=True)):
        name = "Bench" + key
        require(name.casefold() not in used, "Имя уже используется " + name)
        tail = raw[v["address_position"] : v["end"]]
        if v["external"]:
            previous = string(v["address"], True)
            require(tail.startswith(previous), "Смещение адреса изменилось")
            tail = string(PREFIX + key, True) + tail[len(previous) :]
        added.extend(string(name) + I64(ident + i) + U32(uid + 4 * (i + 1)) + tail)
    for i, name in enumerate(DRAFT, len(items) + len(trends)):
        require(name.casefold() not in used, "Повтор имени поля " + name)
        added.extend(string(name) + I64(ident + i) + U32(uid + 4 * (i + 1)) + local_input())
    result = I64(ident + size) + raw[8 : first - 4] + U32(count + size) + raw[first:end] + added + raw[end:]
    after = Layout(result).run().records
    require(after[: len(src)] == src and len(after) == len(src) + size, "Изменены исходные переменные")
    require(
        [r["address"] for r in after[len(src) : len(src) + len(items)]] == [PREFIX + k for k in keys],
        "Ошибка привязки стенда",
    )
    return result


def trends(raw, svr):
    """Add a distinct trend group. Keep all existing group IDs, rows and order."""
    tree = Trends(raw).run()
    records = Layout(svr).run().records
    main, old = resolve(tree, records, 6)
    desired = [only(records, "name", "Bench" + k)["id"] for k in SOURCES]
    require(not set(old).intersection(desired) and len(set(desired)) == 6, "Общая история")
    group_id, _, sections = struct.unpack_from("<III", raw, 8)
    require(
        sections == 1 and group_id > max(g.ident for g in tree.groups.values()) and GROUP not in tree.groups,
        "Неизвестная структура групп",
    )
    pos = 28 + struct.unpack_from("<I", raw, 24)[0]
    require(struct.unpack_from("<I", raw, pos)[0] == len(tree.groups), "Неверное число групп")
    uid = max(tree.uids) + 4
    extra = U32(group_id) + encoded(GROUP) + encoded(BENCH + " · давление, уставка и частоты")
    extra += bytes(1) + U32(uid) + U32(6)
    for i, row in enumerate(main.rows):
        body = bytearray(row.body)
        struct.pack_into("<qI", body, 50, desired[i], uid + 4 * (i + 1))
        extra += replace(row, ident=tree.next_id + i, name=f"BenchLine{i}", body=bytes(body)).pack()
    result = (
        I64(tree.next_id + 6)
        + U32(group_id + 1)
        + raw[12:pos]
        + U32(len(tree.groups) + 1)
        + raw[pos + 4 :]
        + extra
    )
    check = Trends(result).run()
    require(
        all(check.groups[k] == v for k, v in tree.groups.items())
        and [r.variable for r in check.groups[GROUP].rows] == desired,
        "Ошибка группы графика",
    )
    return result


def bench_page(builder, ident, events, drafts):
    rows = []

    def label(key, caption, x, y, width, height, scale=1.0, bg=PANEL, fg=TEXT):
        name = "Bench" + key
        rec = builder.text(name, caption, (x, y, width, height), scale, bg, fg, events.get(name, -1))
        # Use the same standard font as the saved 1920x1080 project.
        body = 6 + len(name)
        rec = rec[: body + 31] + bytes([FONT_REGULAR18]) + rec[body + 32 :]
        if name in ENTRY:
            b = bytearray(rec)
            struct.pack_into("<q", b, body + 75, -1)
            rec = field_record(bytes(b), drafts[name], events[name])
        rows.append(rec)

    button = 0x203745
    label("Base", "", 0, 64, 1920, 1016, bg=BG)
    label("Title", BENCH, 54, 78, 675, 60, 1.5, BG)
    label("Mode", "Режим работы: Нет данных", 734, 78, 736, 60, 1.1, BG, ACCENT)
    label("Counter", "Счётчик ПЛК   —", 1478, 78, 388, 60, 0.95, BG, MUTED)
    label("Status", "Нет данных", 54, 146, 920, 48, 0.94, BG, MUTED)
    label(
        "History",
        "Графики → Контрольный стенд · давление, уставка и частоты",
        982,
        146,
        884,
        48,
        0.90,
        BG,
        ACCENT,
    )
    for j, (key, title) in enumerate([("PV", "Давление, бар"), ("SP", "Уставка ПЛК, бар")]):
        x = 54 + 376 * j
        label(key + "Label", title, x, 208, 360, 44, 0.95, PANEL, MUTED)
        label(key, "—", x, 252, 360, 70, 1.5)
    label("SpLabel", "Черновик, бар", 806, 208, 200, 58, 0.9, PANEL, MUTED)
    label("SpMinus", "−", 1014, 208, 90, 58, 1.15, button, ACCENT)
    label("SpDraft", "—", 1112, 208, 128, 58, 1.1)
    label("SpPlus", "+", 1248, 208, 90, 58, 1.15, button, ACCENT)
    label("SpApply", "Применить", 1350, 208, 274, 58, 1, button, ACCENT)
    label("SpCancel", "Отменить", 1636, 208, 230, 58, 1, button)
    label(
        "SpNote",
        "Шаг уставки 0,1 бар. Изменения применяются только к стенду.",
        806,
        272,
        1060,
        50,
        0.85,
        PANEL,
        MUTED,
    )
    for i in range(1, 5):
        x = 54 + 456 * (i - 1)
        label("Pump" + str(i), "Насос " + str(i), x, 332, 440, 47, 1.2)
        label("Run" + str(i), "Нет данных", x, 379, 440, 42, 0.95, PANEL, MUTED)
        for key, title, pos in [("Hz", "Факт, Гц", 0), ("Hours", "Наработка, ч", 220)]:
            label(key + "Label" + str(i), title, x + pos, 421, 220, 39, 0.90, PANEL, MUTED)
            label(key + str(i), "—", x + pos, 460, 220, 56, 1.4)
        label("HzTarget" + str(i), "Задание, Гц", x, 520, 216, 59, 0.93, PANEL, MUTED)
        label("HzEntry" + str(i), "—", x + 220, 520, 220, 59, 1.12, button, ACCENT)
        label("RemoteStart" + str(i), "Пуск ПЧ " + str(i), x, 591, 214, 62, 0.98, button, 0x81D5A4)
        label("RemoteStop" + str(i), "Стоп ПЧ " + str(i), x + 226, 591, 214, 62, 0.98, button, 0xFFAC9B)
    label(
        "Hint",
        "В ручном режиме нажмите на задание ПЧ, введите от 10 до 50 Гц и нажмите Enter.",
        54,
        675,
        1812,
        48,
        0.91,
        BG,
        MUTED,
    )
    label("RemoteAutoStart", "Пуск стенда в АВТО", 54, 743, 440, 67, 1.0, button, 0x81D5A4)
    label("RemoteAutoStop", "Стоп стенда в АВТО", 510, 743, 440, 67, 1.0, button, 0xFFAC9B)
    label("RemoteConfirmButton", "Подтвердить команду стенда", 966, 743, 896, 67, 1.0, button, 0xFFCB76)
    label("RemoteStatus", "Нет подтверждённого ответа ПЛК стенда", 54, 833, 1812, 96, 1.0)
    label(
        "Note",
        "Перед подтверждением сверьте действие и номер заявки ПЛК. Команда RUN не подтверждает вращение двигателя.",
        54,
        949,
        1812,
        61,
        0.9,
        BG,
        MUTED,
    )
    raw = builder.page("PageControlBench", "Стенд", ident, rows)
    return with_reset_operator_access(raw, tuple(controls()))


def text_bounds(raw, name):
    """Only the two known ACL layouts of the 2.6.15 Text record are accepted."""
    marker = b"\x04\x00" + string(name)
    require(raw.count(marker) == 1, "Проверить компонент " + name)
    body = raw.index(marker) + len(marker)
    require(raw[body + 49 : body + 54] == bytes(5), "Неизвестная подсказка " + name)
    for acl in (bytes(5), struct.pack("<BIqB", 3, 1, 0, 0)):
        if raw.startswith(acl, body + 62):
            caption = body + 136 + len(acl)
            (length,) = struct.unpack_from("<I", raw, caption)
            end = caption + 4 + 2 * length
            require(length <= 4096 and end + 9 <= len(raw), "Длина подписи " + name)
            return body, caption, end, struct.unpack_from("<q", raw, body + 70 + len(acl))[0]
    raise ValueError("Неизвестный доступ к " + name)


def page_list(raw, page):
    """Find the object count of a single-subpage 2.6.15 page."""
    key = string(page)
    require(raw.count(key) == 1, "Проверить страницу " + page)
    view = Layout(raw)
    view.pos = raw.index(key) + len(key)
    view.text(True)
    for fmt in ("q", "I", "q", "q", "q", "I", "I", "B", "I"):
        view.scalar(fmt)
    require(view.scalar("I") == 1, "Неизвестная структура " + page)
    view.text()
    view.text(True)
    view.scalar("q")
    view.scalar("I")
    view.scalar("I")
    view.text()
    for fmt in ("I", "q", "q", "I", "I", "B", "I"):
        view.scalar(fmt)
    offset = view.pos
    n = view.scalar("I")
    require(0 < n < 2000 and raw[view.pos : view.pos + 2] == b"\x04\x00", "Неизвестное начало " + page)
    return offset, n


def text_objects(raw):
    """Only real Text records. Ignore UTF-16 contents and unrelated metadata."""
    for match in re.finditer(rb"\x04\x00(.\x00\x00\x00)(?=[A-Za-z_])", raw, re.S):
        (length,) = struct.unpack("<I", match[1])
        key = raw[match.end() : match.end() + length]
        if not 1 <= length <= 100 or not re.fullmatch(rb"[A-Za-z_]\w*", key):
            continue
        name = key.decode("ascii")
        body, at, end, event = text_bounds(raw, name)
        yield name, body, at, end, event


def display_names(raw):
    """Update visible names without rewriting historian keys or lookup paths."""
    edits = []
    for name, body, at, end, event in text_objects(raw):
        old = raw[at + 4 : end].decode("utf-16le")
        new = old
        if name in {"ProcessTitle", "R4Heading", "UiRow0Name"}:
            new = SITE
        elif name == "UiOverviewCount0":
            new = "Станций в обзоре   2     ·     Сводка по рабочей станции     ·     Стенд отдельно"
        elif name == "UiOverviewMetric0Label":
            new = "РАБОЧИХ СТАНЦИЙ"
        elif name == "UiOverviewMetric0Note":
            new = "Без контрольного стенда"
        elif name == "UiOverviewRowMeta" and old.startswith("Стенд"):
            new = "Рабочая станция"
        elif name == "UiOverviewFooter" and old.startswith("Показана 1 станция"):
            new = "Контрольный стенд показан отдельно."
        elif name == "WndR4Heading":
            new = "Режим работы: Нет данных"
        elif name == "OdMode":
            new = "Нет данных"
        elif name == "RemoteTitle":
            new = SITE + " · Пуск / Стоп"
        elif re.match(r"^Ошский(?:\s|$)", old):
            new = SITE + old[6:]
        elif name == "UiWindow0Heading" or old == "Насосная станция · стенд":
            new = SITE
        if new != old:
            edits.append((at, end, string(new, True)))
    for at, end, new in reversed(edits):
        raw = raw[:at] + new + raw[end:]
    return raw


def page_texts(raw, page):
    """Read one Text-only page and its complete bounds before appending."""
    offset, n = page_list(raw, page)
    pos = offset + 4
    records = {}
    for _ in range(n):
        (length,) = struct.unpack_from("<I", raw, pos + 2)
        require(0 < length <= 128 and raw[pos : pos + 2] == b"\x04\x00", "Неизвестный объект " + page)
        key = raw[pos + 6 : pos + 6 + length].decode("ascii")
        body, _, end, _ = text_bounds(raw, key)
        rect = struct.unpack_from("<4f", raw, body + 8)
        require(all(math.isfinite(a) for a in rect) and min(rect[2:]) >= 0, "Проверить размеры " + key)
        records[key] = rect
        pos = end + 9
    return offset, pos, records


def backdrop(key, rect):
    return key.endswith("Background") and rect[2] >= 1800 and rect[3] >= 850


def station_backdrops(raw, records):
    """Identify only the measured, inert layers under the visible R4 title."""

    def passive(name, rect, expected):
        if records.get(name) != rect:
            return False
        _, at, end, event = text_bounds(raw, name)
        # The 64-bit variable binding is 30 bytes before the caption in both ACL layouts.
        return (
            event == -1
            and struct.unpack_from("<q", raw, at - 30)[0] == -1
            and raw[at + 4 : end].decode("utf-16le").strip() == expected
        )

    if not passive("R4Surface", (0, 64, 1920, 1016), ""):
        return set()
    layers = {"R4Surface"}
    if records.get("R4Heading") == (54, 83, 770, 48):
        front = text_bounds(raw, "R4Heading")[0]
        for name, rect, caption in (
            ("UiMainHeading", (280, 72, 1600, 60), ""),
            ("ProcessTitle", (280, 78, 1190, 58), SITE),
        ):
            if passive(name, rect, caption):
                body = text_bounds(raw, name)[0]
                if (
                    raw[body + 29] == 0
                    or struct.unpack_from("<I", raw, body + 54)[0]
                    < struct.unpack_from("<I", raw, front + 54)[0]
                ):
                    layers.add(name)
    return layers


def overview_row(records):
    """Fit below the existing table, including its footer and help text."""
    x, y, _, h = records["UiRow0Name"]
    top = y + h + 18
    require(0 < x <= 410 and y >= 64 and h >= 28, "Проверить обзор")
    height = max(h, 54)
    for key, rect in sorted(records.items(), key=lambda item: item[1][1]):
        left, start, width, tall = rect
        if backdrop(key, rect) or left + width <= x or left >= 1866 or start + tall <= top:
            continue
        if start >= top + height:
            break
        top = start + tall + 12
    require(top + height <= 1030, "Нет свободной строки обзора для стенда")
    return x, top, 1866 - x, height


def add_label(raw, page, anchor, record, click=-1, *, underlay=()):
    """Append a Text with a fresh z-index. Original events and ACLs are preserved."""
    offset, pos, records = page_texts(raw, page)
    name = record[6 : 6 + struct.unpack_from("<I", record, 2)[0]].decode("ascii")
    require(anchor in records and string(name) not in raw, "Нужна проверка " + name)
    body, _, _, event = text_bounds(record, name)
    require(event == click, "Проверить обработчик " + name)
    x, y, w, h = struct.unpack_from("<4f", record, body + 8)
    for key, (left, top, width, height) in records.items():
        if key in underlay or backdrop(key, records[key]):
            continue
        require(
            x + w <= left or x >= left + width or y + h <= top or y >= top + height,
            name + " пересечёт " + key,
        )
    addition = bytearray(record)
    addition[body + 31] = FONT_REGULAR18
    struct.pack_into("<I", addition, body + 54, len(records))
    result = raw[:offset] + U32(len(records) + 1) + raw[offset + 4 : pos] + addition + raw[pos:]
    require(
        page_texts(result, page)[2] == dict(records, **{name: (x, y, w, h)}), "Проверить добавление " + name
    )
    return result


def station_mode(raw, builder):
    """Keep the full timer when the short station name leaves room beside it."""
    _, _, records = page_texts(raw, "PageProcess")
    width = 446
    gap = 12
    layers = station_backdrops(raw, records)
    # In FullBuild the legacy ProcessTitle is under the actual R4Heading.
    anchors = ("R4Heading",) if "R4Heading" in records else ("ProcessTitle", "R3Wait")
    for key in anchors:
        at, _, _, event = text_bounds(raw, key)
        x, y, w, h = records[key]
        if event != -1 or x < 0 or x + w > 1920 or h < 32 or y < 64 or y > 390:
            continue
        if key != "R3Wait":
            title_width = min(320, w - gap - width)
            if title_width < 300:
                continue
            rect = (x + title_width + gap, y, width, h)
            keep = (x, y, title_width, h)
        else:
            if w < width + gap + 460:
                continue
            rect = (x, y, width, h)
            keep = (x + width + gap, y, w - width - gap, h)
        left, top, wide, tall = rect
        if any(
            not (left + wide <= a or left >= a + c or top + tall <= b or top >= b + d)
            for name, (a, b, c, d) in records.items()
            if name != key and name not in layers and not backdrop(name, records[name])
        ):
            continue
        template = builder.text("CabinetSelector", "Режим работы: Нет данных", rect, 0.82, bg=BG, fg=ACCENT)
        new = bytearray(raw)
        struct.pack_into("<4f", new, at + 8, *keep)
        limit = 0.76 if key == "R3Wait" else 1.28
        struct.pack_into("<f", new, at + 32, min(limit, struct.unpack_from("<f", raw, at + 32)[0]))
        return add_label(bytes(new), "PageProcess", key, template, underlay=layers)
    raise ValueError("Свободное поле для режима шкафа не найдено")


def pages(raw, events, drafts):
    ident, count = struct.unpack_from("<qI", raw)
    require(
        1 <= count < 100 and count <= ident <= 1000 and string("PageControlBench") not in raw,
        "Проверить набор страниц",
    )
    builder = Builder(json.loads((ROOT / "ui/native-console/catalog.json").read_text("utf8")))
    builder.uid = 2_600_000
    original = raw
    for name in ("ProcessTitle", "UiRow0Name", "RemoteTitle", "OdMode"):
        text_bounds(raw, name)
    raw = station_mode(display_names(raw), builder)
    for name in ("UiRow0Mode", "OdMode"):
        if b"\x04\x00" + string(name) in raw:
            body = text_bounds(raw, name)[0]
            (width,) = struct.unpack_from("<f", raw, body + 16)
            (scale,) = struct.unpack_from("<f", raw, body + 32)
            raw = raw[: body + 32] + struct.pack("<f", min(scale, width / 218)) + raw[body + 36 :]
    _, _, overview = page_texts(raw, "PageUiOverview")
    click = events["BenchOverview"]
    row = builder.text(
        "BenchOverview",
        BENCH + "     Нет данных     →  Стенд",
        overview_row(overview),
        0.94,
        bg=PANEL,
        fg=ACCENT,
        event=click,
    )
    raw = add_label(raw, "PageUiOverview", "UiRow0Name", row, click)
    bench = bench_page(builder, ident, events, drafts)
    require(
        all(string(r["name"]) not in original and U32(r["uid"]) not in original for r in builder.objects),
        "Имя или идентификатор уже занят",
    )
    result = I64(ident + 1) + U32(count + 1) + raw[12:] + bench
    for name, num in events.items():
        if name in ENTRY:
            require(field_info(result, name) == (drafts[name], num), "Проверить ввод " + name)
        else:
            require(text_bounds(result, name)[3] == num, "Проверить связь события " + name)
    return result


def replace_once(text, expr, value):
    text, count = re.subn(expr, lambda _: value, text, flags=re.I | re.M)
    require(count == 1, "Неоднозначная строка скрипта " + expr)
    return text


def console(text):
    require("CabinetSelector" not in text and "BenchPaint" not in text, "Правка уже установлена")
    start = list(re.finditer(r"^procedure\s+R3Update\b", text, re.M | re.I))
    require(start, "Нет R3Update")
    start = start[-1].start()
    before, update = text[:start], text[start:]
    require(re.search(r"UiWord\(0,\s*'StationMode',\s*Mode\)", update, re.I), "Нет чтения режима")
    read = re.search(
        r"if\s+not\s+UiWord\(0,\s*'StationMode',\s*Mode\)\s*then\s*Mode\s*:=\s*-1;", update, re.I
    )
    require(read and read.end() < update.index("R4LinkText.Text"), "Нет сброса плохого режима")
    # Repair the three literals ONLY in the Live/Mode=0 block. Reject a different predicate.
    gate = r"(?im)^[ \t]*if\s+Live\s+and\s*\(\s*Mode\s*=\s*0\s*\)\s+then\s*begin\s*"
    matches = list(re.finditer(gate, update))
    require(len(matches) == 1, "Неоднозначная ветка нулевого режима")
    i = matches[0].end()
    j = update.index("end;", i)
    require(
        j - i < 600 and len(re.findall(r"\bRole\s*:=", update[i:j], re.I)) == 3, "Проверить ветку участия"
    )
    original = update[i:j]
    for line in MEMBERSHIP[2:5]:
        label = line.split("'")[1]
        lost = label.encode("ascii", "replace").decode("ascii")
        original = replace_once(
            original,
            r"\bRole\s*:=\s*'(?:%s|%s)'" % (re.escape(label), re.escape(lost)),
            "Role:='" + label + "'",
        )

    def normalize(s):
        return re.sub(r"\s+", "", s).casefold()

    require(normalize(original) == normalize("".join(MEMBERSHIP[2:5])), "Изменилась проверка участия")
    update = update[:i] + original + update[j:]
    # The old selector occupied the title. Remove the entire known block,
    # including its case, so a condition cannot capture the following line.
    pattern = (
        r"(?im)^[ \t]*if\s*\(not\s+Live\)\s*or\s*\(Mode\s*<\s*0\)\s*then\s*"
        r"ProcessTitle\.Text\s*:=\s*'[^'\n]+'\s*else\s+case\s+R4ModeGroup\(Mode\)\s+of\s*"
        + "".join(
            r"%s\s*ProcessTitle\.Text\s*:=\s*'[^'\n]+';\s*" % v for v in ("0:", "1:", "2:", "3:", "else")
        )
        + r"end;[ \t]*\n"
    )
    update = replace_once(update, pattern, "")
    update = replace_once(
        update,
        r"^[ \t]*R4LinkText\.Text\s*:=\s*Reason;",
        "  R4LinkText.Text:=Reason;\n  CabinetSelector.Text:='Режим работы: '+CabinetModeName(Live,Mode);",
    )
    update = replace_once(
        update,
        r"^[ \t]*WndR4Heading\.Text\s*:=\s*ProcessTitle\.Text;",
        "  WndR4Heading.Text:=CabinetSelector.Text;",
    )
    require(not re.search(r"\bProcessTitle\.Text\s*:=", update, re.I), "Обнаружена вторая запись заголовка")
    if re.search(r"^function\s+UiMode\(", before, re.I | re.M):
        before = mode_captions(before, "UiMode")
    names = re.search(r"(?ims)^function UiName\(Index:\s*Integer\):\s*string;.*?^end;", before)
    require(names, "Проверить функцию имени станции")
    label = replace_once(names[0], r"\b0:\s*Result\s*:=\s*'[^'\n]*';", "0: Result := '" + SITE + "';")
    return before[: names.start()] + label + before[names.end() :] + MODE + "\n\n" + update


def mode_captions(text, procedure):
    block = re.search(r"(?ims)^function\s+" + procedure + r"\([^\n]+\)\s*:\s*string;\s*begin\b.*?^end;", text)
    require(block, "Проверить расшифровку " + procedure)
    after = block[0]
    for key, new in [
        ("СТОП", "Не выбран"),
        ("АВТО", "Автоматический"),
        ("РУЧНОЙ", "Ручной"),
        ("ОШИБКА СЕЛЕКТОРА", "Ошибка селектора"),
    ]:
        after = replace_once(after, "'" + key + "'", "'" + new + "'")
    return text[: block.start()] + after + text[block.end() :]


PUBLIC = """procedure BenchTickUi;
procedure BenchConnected;
procedure BenchEditFrequency(Pump: Integer; const Input, Client, UserLabel: string; UserID: Int64);
procedure BenchOshRemotePrepare(Action: Integer; const Client, UserLabel: string; UserID: Int64);
procedure BenchOshRemoteConfirm(const Client, UserLabel: string; UserID: Int64);
procedure BenchAdjust(Delta: Integer; const Client, UserLabel: string; UserID: Int64);
procedure BenchHistoryOpen(const Client: string);"""
TIMER = """procedure BenchTickUi;
begin
  BenchPaint;
  BenchOshRemoteObserve;
  BenchSpObserve;
  BenchFrequencyObserve;
end;

procedure BenchHistoryOpen(const Client: string);
var Group: TM_TrendGroup;
begin
  if Client='' then Exit;
  Group:=GetTrendGroupByName('BenchPressureAndHz');
  if Group=nil then Exit;
  GoToTrendsGroupClient(Client,Group.ID,Now-1/24.0,Now);
end;"""


def observer():
    """Keep the same page for inspection, with no dispatch code or writable OPC controls."""
    disable = "\n".join(f"  {key}.Enabled:=False;" for key in (*controls(), *ENTRY))
    targets = "\n".join(
        f"""  Display:='—';
  if Live and BenchRead('Pump{i}ManualFrequencyViewRaw',Raw) and
     (Raw>=100) and (Raw<=500) then Display:=FormatFloat('0.0',Raw/10.0);
  if not {field}.Outer then
    if {field}.AsStr<>Display then {field}.Value:=Display;"""
        for i, field in enumerate(DRAFT, 1)
    )
    return f"""procedure BenchConnected;
begin
{disable}
  BenchHint.Text:='Просмотр стенда. Для управления требуется проверенная конфигурация MasterOPC.';
  BenchSpNote.Text:='Изменение уставки отключено.';
  BenchRemoteStatus.Text:='Управление стендом отключено.';
  BenchNote.Text:='Проверьте, что показания относятся к стенду.';
end;

procedure BenchTickUi;
var Live: Boolean; Raw: Int64; Display: string;
begin
  BenchConnected;
  BenchPaint;
  Live:=BenchFresh;
{targets}
end;"""


def diagnostics(text, *, view_only=False):
    require("BenchTickUi" not in text, "Стенд уже добавлен")
    for key in (
        "SpControlActor",
        "SpControlSeconds",
        "SpPressureValid",
        "ProcessOPCHost",
        "ProcessOPCServer",
        "StationModeNote",
        "OshRemoteConfirm",
        "OshRemotePrepare",
    ):
        require(key in text, "Отсутствует " + key)
    text = mode_captions(text, "StationModeName")
    text = replace_once(
        text,
        r"'Выбран СТОП\. Состояние ПЧ показано отдельно\.'",
        "'Режим работы не выбран. Переключатель в положении 0.'",
    )
    text = text.replace("'Ошский. Пуск / Стоп'", "'" + SITE + ". Пуск / Стоп'")
    text = text.replace("'Ошский. Управление. '", "'" + SITE + ". Управление. '")
    # A legacy timer can redraw the top heading after OperatorConsole.
    text = re.sub(
        r"(?im)^[ \t]*ProcessTitle\.Text\s*:=\s*'[^'\n]*'\s*\+\s*ModeText;",
        "  ProcessTitle.Text:='" + SITE + "';",
        text,
    )
    if view_only:
        public = "\n".join(
            line
            for line in PUBLIC.splitlines()
            if line.startswith(
                ("procedure BenchTickUi;", "procedure BenchConnected;", "procedure BenchHistoryOpen(")
            )
        )
        declarations, code = BENCH_GLOBALS, observer()
        timer = TIMER[TIMER.index("procedure BenchHistoryOpen(") :]
    else:
        public, timer = PUBLIC, TIMER
        declarations, code = control_code()
    text = replace_once(text, r"^interface[ \t]*$", "interface\n" + public)
    text = replace_once(text, r"^implementation[ \t]*$", "implementation\n" + declarations)
    return replace_once(text, r"^end\.\s*\Z", bench_code() + "\n" + code + "\n" + timer + "\nend.")


def scripts(raw, *, view_only=False):
    """Retain all native event IDs and headers. The bench owns its click events."""
    rows = parse_scripts(raw)
    updated = list(rows)
    first, folder = struct.unpack_from("<qI", raw)
    count_at = 16 + folder
    require(struct.unpack_from("<I", raw, count_at)[0] == len(rows), "Неизвестная папка скриптов")

    def change(name, transform):
        (i,) = [i for i, r in enumerate(rows) if r[1] == name]
        row = rows[i]
        updated[i] = (*row[:3], transform("\n".join(row[3])).split("\n"))

    change("OperatorConsole", console)
    change("StationDiagnostics", lambda s: diagnostics(s, view_only=view_only))
    change(
        "StationDiagnosticsTimer",
        lambda s: replace_once(s, r"\bOshRemoteObserve;", "OshRemoteObserve;\n  BenchTickUi;"),
    )
    change(
        "RemoteConnected_Event",
        lambda s: replace_once(
            s, r"\bOshRemoteClientConnected;", "OshRemoteClientConnected;\n  BenchConnected;"
        ),
    )
    names = {r[1]: r for r in rows}
    require(len(names) == len(rows), "Повтор имени события")
    event_header = names["RemoteAutoStart_Event"][2]
    actions = {
        **controls(),
        **inputs(),
        "BenchOverview": "UiGoPage('PageControlBench',GetClientName);",
        "BenchHistory": "BenchHistoryOpen(GetClientName);",
    }
    if view_only:
        for key in (*controls(), *ENTRY):
            actions[key] = "BenchConnected;"
    events = {}
    for key, statement in actions.items():
        require(key + "_Event" not in names, "Повтор события " + key)
        ident = first + len(events)
        events[key] = ident
        updated.append((ident, key + "_Event", event_header, ["begin", "  " + statement, "end."]))

    def records(items):
        return b"".join(
            I64(num) + string(name, True) + header + pack(lines) for num, name, header, lines in items
        )

    require(records(rows) == raw[count_at + 4 :], "Проверить хранение скриптов")
    result = I64(first + len(events)) + raw[8:count_at] + U32(len(updated)) + records(updated)
    require(parse_scripts(result) == updated, "Нарушен состав скриптов")
    for _, name, _, body in updated:
        for line in body:
            if re.search(r"\b(?:ProcessTitle|R4Heading)\.Text\s*:=", line, re.I):
                require(SITE in line, "Изменяемый заголовок в " + name)
    return result, events


INPUTS = ("Scripts/Scripts.ssc", "Pages.spg", "Windows.swn", "Variables.svr", "Trends.str")


def stage(project, profile, output, *, view_only=False):
    """Return a file-only delta in a new directory outside live project trees."""
    require(__debug__, "Нельзя отключать проверки формата")
    dest = output.resolve()
    src = project.resolve(strict=True)
    require(
        not output.is_symlink()
        and not dest.exists()
        and dest != src
        and src not in dest.parents
        and all(
            p.name.casefold() not in ("projects", "servercfg") and not (p / "Project.spr").exists()
            for p in (dest, *dest.parents)
        ),
        "Нужна новая папка вне проектов",
    )
    require(view_only == (profile is None), "Для управления нужен сохранённый профиль MasterOPC")
    files = [project, project / "Scripts", *(project / f for f in INPUTS)]
    if profile is not None:
        files.append(profile)
    for p in files:
        require(
            not p.is_symlink()
            and not (getattr(p.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
            "Обнаружена ссылка",
        )
    original = {f: (src / f).read_bytes() for f in INPUTS}
    data = None if view_only else profile.read_bytes()
    profile_copy = None if view_only else manual_profile(data)
    script, events = scripts(original[INPUTS[0]], view_only=view_only)
    win = display_names(original[INPUTS[2]])
    variables_after = variables(original[INPUTS[3]], view_only=view_only)
    page = pages(original[INPUTS[1]], events, draft_ids(variables_after))
    trend = trends(original[INPUTS[4]], variables_after)
    updated = dict(zip(INPUTS, (script, page, win, variables_after, trend), strict=True))
    require(
        (view_only or profile.read_bytes() == data)
        and all((src / f).read_bytes() == b for f, b in original.items()),
        "Исходные файлы изменились",
    )
    if profile_copy is not None:
        updated["MasterOPC/" + PROFILE] = profile_copy
    dest.mkdir(mode=0o700)
    if profile_copy is not None:
        (dest / "MasterOPC").mkdir(mode=0o700)
    (dest / "Scripts").mkdir(mode=0o700)
    for name, body in updated.items():
        with (dest / name).open("xb") as stream:
            stream.write(body)
        require((dest / name).read_bytes() == body, "Повреждение записи " + name)
    require(
        (view_only or profile.read_bytes() == data)
        and all((src / f).read_bytes() == b for f, b in original.items()),
        "Исходные файлы изменились после сборки. Не использовать результат.",
    )
    return len(events)


def choose_files(view_only=False):
    import tkinter as tk
    from tkinter import filedialog, messagebox

    root = tk.Tk()
    root.withdraw()
    try:
        source = filedialog.askopenfilename(
            title="Выберите Project.spr в сохранённой копии Oshsky-Selector-25-FullBuild",
            filetypes=[("Simple-SCADA", "Project.spr")],
        )
        if not source:
            return
        profile = None
        label = "Kut-Stand-View-26" if view_only else "Kut-Stand-26"
        if not view_only:
            profile = filedialog.askopenfilename(
                title="Выберите сохранённую конфигурацию MasterOPC с обоими узлами",
                filetypes=[("MasterOPC", "*.mbp")],
            )
            if not profile:
                return
        parent = filedialog.askdirectory(title=f"Где создать папку {label} вне Projects?", mustexist=True)
        if not parent:
            return
        dest = Path(parent) / label
        stage(Path(source).parent, Path(profile) if profile else None, dest, view_only=view_only)
        title = (
            "Пять файлов СКАДА. Стенд только для просмотра."
            if view_only
            else "Пять файлов СКАДА и отдельный профиль MasterOPC."
        )
        messagebox.showinfo(
            "Подготовка завершена",
            f"{title}\n{dest}\nНужна компиляция в Simple-Editor. Запуска не было.",
        )
    except Exception as exc:
        messagebox.showerror(
            "Сборка не завершена", f"{type(exc).__name__}  {exc}\nНе применять частичные файлы."
        )
    finally:
        root.destroy()


if __name__ == "__main__":
    import sys

    if len(sys.argv) == 1 or sys.argv[1:] == ["--view-only"]:
        choose_files(len(sys.argv) > 1)
        sys.exit(0)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("project", type=Path)
    cli.add_argument("--view-only", action="store_true", help="Только просмотр стенда, без профиля MasterOPC")
    cli.add_argument("saved_mbp", type=Path, nargs="?")
    cli.add_argument("new_folder", type=Path)
    args = cli.parse_args()
    print(
        "OFFLINE. Обработчиков стенда",
        stage(args.project, args.saved_mbp, args.new_folder, view_only=args.view_only),
    )

"""Build an inactive Simple-SCADA 2.6.15 source copy of Kut-Stand-Check, with no devices or services."""

import argparse
import hashlib
import re
import stat
import struct
from pathlib import Path

from build_native_operator_console_01 import FONT_REGULAR18, I64, U32, Builder, string
from oshsky_pair_v3_layout import PAGES, SITES, layout
from oshsky_pair_v3_scripts import scripts
from prepare_oshsky_pair_opc import PAIR_PROFILE, VERSION_TAGS, pair_profile, read_nodes, validate
from prepare_oshsky_pair_scada import (
    GROUP,
    OPERATOR,
    PREFIX,
    field_info,
    field_record,
    local_input,
    page_list,
    text_bounds,
)
from prepare_oshsky_trends import SOURCES, Layout, Trends, require, resolve

KUT = "codex.Device1."
PAGES_FILE, SCRIPT, SVR, TRENDS, MESSAGES, GROUPS = (
    "Pages.spg",
    "Scripts/Scripts.ssc",
    "Variables.svr",
    "Trends.str",
    "Messages.smg",
    "Messages.smgr",
)
SOURCES_ONLY = (
    PAGES_FILE,
    SCRIPT,
    SVR,
    TRENDS,
    MESSAGES,
    GROUPS,
    "Project.spr",
    "Variables.svrr",
    "Groups.seg",
    "Windows.swn",
    "Servers.ssr",
)
EXTRA = (
    "LeaderPump",
    "FollowersFrequencyRaw",
    "RotationIntervalMinutes",
    "RotationElapsedMinutes",
    "RotationPhase",
    "AlarmLo",
    "AlarmHi",
    "CurrentExportVersion",
    "CurrentExportHeartbeat",
    "FaultExportVersion",
    "FaultExportHeartbeat",
    *(f"Pump{i}AutoMember" for i in range(1, 5)),
    *(
        f"Vfd{i}{suffix}"
        for i in range(1, 5)
        for suffix in (
            "CurrentSnapshotRaw",
            "FaultConfirmed",
            "FaultOwnFresh",
            "FaultSequence",
            "NativeState",
        )
    ),
)


def words(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def message_groups(raw):
    """Read the entire tree, including the root entry. Never renumber an archive."""
    view = Layout(raw)
    ids = {}

    def children(depth):
        count = view.scalar("I")
        require(depth < 24 and count < 4096, "Структура групп журнала")
        for _ in range(count):
            ident, title, kind = view.scalar("I"), view.text(), view.scalar("I")
            require(ident not in ids and kind in (75, 76), "Нестандартная группа журнала")
            ids[ident] = (title, kind)
            children(depth + 1)

    children(0)
    require(view.pos == len(raw) and ids.get(0, ("", 0))[1] == 75, "Конец дерева сообщений")
    return ids


def append_groups(raw):
    old = message_groups(raw)
    require(all(i in old for i in range(1, 5)), "Нет архивов четырёх ПЧ")
    titles = [s + " · аварии и события" for s in SITES]
    require(not set(titles).intersection(x[0] for x in old.values()), "Группы станций уже есть")
    ids = [max(old) + 1, max(old) + 2]
    result = (
        U32(words(raw, 0) + 2)
        + raw[4:]
        + b"".join(U32(i) + string(title) + U32(76) + U32(0) for i, title in zip(ids, titles, strict=True))
    )
    expected = dict(old)
    expected.update({i: (name, 76) for i, name in zip(ids, titles, strict=True)})
    require(message_groups(result) == expected, "Сверка старых и новых групп")
    return result, ids


def free_block(cursor, existing, count):
    """Find a contiguous run including one extra free ID for the saved cursor.

    Native project IDs can be sparse. A high existing ID is not necessarily
    in the next allocation range. Never backfill below the saved cursor.
    """
    used = sorted(existing)
    require(0 <= cursor and count > 0 and len(used) == len(set(used)), "Некорректный список номеров")
    for occupied in used:
        if occupied > cursor + count:
            break
        if occupied >= cursor:
            cursor = occupied + 1
    require(cursor + count < 2**63, "Нет свободного диапазона номеров")
    return cursor


def bindings(raw, trends, profile, screens, *, keep_117=False):
    """Add bench items and the version tags available in the chosen profile. Inputs stay local."""
    require(validate(profile) == 117, "Ожидается штатный профиль 117")
    nodes = {
        n["NameInTree"]: {v["NameInTree"]: v for v in n["device"]["tag"]}
        for n in read_nodes(profile)
        if n["NameInTree"] in ("codex", "Стенд")
    }
    tree = Layout(raw).run()
    records = tree.records
    external = [v for v in records if v["external"]]
    by_addr = {v["address"]: v for v in external}
    required = {KUT + k for k in nodes["codex"]}
    required.update(PREFIX + k for k in nodes["Стенд"])
    require(
        len(external) == len(by_addr) == 159
        and set(by_addr) <= required
        and sum(k.startswith(KUT) for k in by_addr) == 117,
        "Нужна исходная копия 117 + 42",
    )
    names = {v["name"].casefold(): v for v in records}
    require(
        len(names) == len(records) and len({v["id"] for v in records}) == len(records), "Повтор переменной"
    )
    for v in external:
        require(
            v["bit"] == -1 and v["type"] == 7 and not v["offset"] and not v["scaling"],
            "Нужна карта DA без смещения и масштабирования",
        )
    chart = Trends(trends).run()
    _, keys = resolve(chart, records, 6)
    bench = [names[("Bench" + s).casefold()] for s in SOURCES]
    require(
        all(not r["external"] and not r["offset"] and not r["scaling"] for r in bench)
        and [r.variable for r in chart.groups[GROUP].rows] == [v["id"] for v in bench]
        and not set(keys).intersection(v["id"] for v in bench),
        "Смешаны ряды графиков",
    )
    count_at = by_addr[KUT + "MapVersion"]["start"] - 4
    end = records[-1]["end"]
    count = words(raw, count_at)
    require(
        count == sum(r["start"] >= count_at + 4 for r in records) and raw[end:] == bytes(4),
        "Нестандартная последняя группа переменных",
    )
    # A 117-tag server cannot subscribe to these names. PairHzAvailable
    # still requires both good version readings, so Hz remains read-only.
    versions = () if keep_117 else VERSION_TAGS
    guards = {base + key for base in (KUT, PREFIX) for key in versions}
    size = len(EXTRA) + len(guards) + sum(t.field for tiles in screens.values() for t in tiles)
    next_id = free_block(struct.unpack_from("<q", raw)[0], (r["id"] for r in records), size)
    uid = max(words(raw, v["body"]) for v in records)
    additions = []

    def add(name, tail):
        require(name.casefold() not in names, "Имя переменной занято")
        i = next_id + len(additions)
        names[name.casefold()] = i
        additions.append(string(name) + I64(i) + U32(uid + 4 * (len(additions) + 1)) + tail)
        return i

    for tag in EXTRA:
        require(
            nodes["Стенд"][tag]["Access"] == "ReadOnly" and PREFIX + tag not in by_addr,
            "Неизвестное право или повтор тега Стенда",
        )
        ref = by_addr[KUT + tag]
        pos = ref["address_position"]
        addr = string(ref["address"], True)
        require(raw.startswith(addr, pos), "Проверить адрес переменной")
        add("V3Bench" + tag, string(PREFIX + tag, True) + raw[pos + len(addr) : ref["end"]])
    for station, base in (("Kut", KUT), ("Bench", PREFIX)):
        ref = by_addr[base + "PlcSchemaVersion"]
        pos = ref["address_position"]
        addr = string(ref["address"], True)
        require(raw.startswith(addr, pos), "Проверить образец версии")
        for key in versions:
            add("V4" + station + key, string(base + key, True) + raw[pos + len(addr) : ref["end"]])
    drafts = {
        t.name: add(t.name + "Buf", local_input()) for tiles in screens.values() for t in tiles if t.field
    }
    result = (
        I64(next_id + len(additions))
        + raw[8:count_at]
        + U32(count + len(additions))
        + raw[count_at + 4 : end]
        + b"".join(additions)
        + raw[end:]
    )
    after = Layout(result).run().records
    used = {r["id"] for r in after}
    require(
        len(additions) == size
        and len(used) == len(after)
        and struct.unpack_from("<q", result)[0] not in used,
        "Конфликт номеров переменных",
    )
    require(
        result[count_at + 4 : end] == raw[count_at + 4 : end] and result[8:count_at] == raw[8:count_at],
        "Изменились байты исходных переменных",
    )
    require(
        after[: len(records)] == records and len(after) == len(records) + len(additions), "Изменилась база"
    )
    require(
        {v["address"] for v in after if v["external"]} == by_addr.keys() | guards | {PREFIX + k for k in EXTRA},
        "Расхождение адресов",
    )
    require(
        len(drafts) == 12
        and all(
            not r["external"] and not r["address"] and r["type"] == 12 and drafts[r["name"][:-3]] == r["id"]
            for r in after[-12:]
        ),
        "Привязка локального ввода",
    )
    return result, drafts


def page_span(data, page):
    """Bound each subpage from the record count, including native fields and TrendViewer."""
    count_at, count = page_list(data, page)
    pos = count_at + 4
    objects = {}
    for index in range(count):
        code = struct.unpack_from("<H", data, pos)[0]
        n = words(data, pos + 2)
        require(n <= 128, "Длина имени на странице " + page)
        body = pos + 6 + n
        name = data[pos + 6 : body].decode("ascii")
        require(name not in objects, "Повтор имени на " + page)
        if not name:
            # 2.6.15 can save the second of BenchSPLabel / BenchSpLabel without a
            # name. Locate by its own bounds, never by searching for empty bytes.
            caption = string("Черновик, бар", True)
            end = body + 141 + len(caption) + 9
            require(
                page == "PageControlBench"
                and index == 10
                and code == 4
                and tuple(objects)[-2:] == ("BenchSPLabel", "BenchSP")
                and data[body + 49 : body + 54] == bytes(5)
                and data[body + 62 : body + 67] == bytes(5)
                and data[body + 75 : body + 107] == bytes([255]) * 32
                and data[body + 111 : body + 119] == I64(-1)
                and data.startswith(caption, body + 141)
                and data.startswith(b"\x04\x00" + string("BenchSpMinus"), end),
                "Проверить безымянную подпись на " + page + " у объекта " + str(index),
            )
        elif code == 4:
            off, _, end, _ = text_bounds(data, name)
            require(off == body, "Граница текста " + name)
            end += 9
        elif code == 5:
            require(data[body + 62 : body + 76] == OPERATOR, "Права поля " + name)
            end = body + 150 + 4 + 2 * words(data, body + 150) + 32
        elif code == 10 and name == "TrendViewer1" and page == "PageUiCharts":
            end = body + 302
        else:
            raise ValueError(f"Объект {index} вида {code} на {page}, нужна сверка")
        require(end <= len(data), "Граница списка объектов")
        objects[name] = (data[pos:end], 6 + n)
        pos = end
    require(
        pos == len(data) or (1 <= words(data, pos) <= 128 and data[pos + 4 : pos + 8] == b"Page"),
        "Проверить окончание " + page,
    )
    return count_at, pos, objects


def build_pages(raw, screens, events, drafts):
    """Keep the original script-bound controls, but make them invisible and inert."""
    builder = Builder({"stations": []})
    builder.uid = 3_600_000
    changes = []
    for page, tiles in screens.items():
        at, end, old = page_span(raw, page)
        rows, reset = [], []
        for name, (record, off) in old.items():
            b = bytearray(record)
            if re.fullmatch("StationReset[1-4]", name):
                require(page == PAGES[0] and b[off + 62 : off + 76] == OPERATOR, "Проверить защиту сброса")
                struct.pack_into("<4f", b, off + 8, 334 + 466 * (int(name[-1]) - 1), 575, 130, 38)
                reset.append(bytes(b))
            else:
                b[off + 29 : off + 31] = bytes(2)
                rows.append(bytes(b))
        for tile in tiles:
            key = tile.name
            require(string(key) not in raw and U32(builder.uid + 4) not in raw, "Повтор имени " + key)
            event = events.get(key, -1)
            record = builder.text(
                key, tile.caption, tile.rect, tile.scale, tile.bg, tile.fg, -1 if tile.field else event
            )
            off = 6 + len(key)
            b = bytearray(record)
            b[off + 31] = FONT_REGULAR18
            if tile.field:
                b = bytearray(field_record(bytes(b), drafts[key], event))
            elif tile.operator:
                b[off + 62 : off + 67] = OPERATOR
            if tile.hidden:
                b[off + 29] = 0
            rows.append(bytes(b))
        changes.append((at, end, builder.serialize_page(b"", rows + reset)))
    result = raw
    for start, end, data in sorted(changes, reverse=True):
        result = result[:start] + data + result[end:]
    marker = string("PageProcess")
    pos = result.index(marker) + len(marker)
    end = pos + 4 + 2 * words(result, pos)
    require(result[pos + 4 : end].decode("utf-16-le") in ("Станция", "Ошский"), "Название вкладки станции")
    result = result[:pos] + string("Ошский", True) + result[end:]
    for page, tiles in screens.items():
        _, _, check = page_span(result, page)
        for tile in tiles:
            rec, off = check[tile.name]
            require(bool(rec[off + 29]) != tile.hidden, "Видимость " + tile.name)
            if tile.operator:
                require(rec[off + 62 : off + 76] == OPERATOR, "Права оператора")
            if tile.field:
                require(
                    field_info(rec, tile.name) == (drafts[tile.name], events[tile.name]), "Поле " + tile.name
                )
            else:
                require(text_bounds(rec, tile.name)[3] == events.get(tile.name, -1), "Событие " + tile.name)
    return result


def transform(files, profile, *, keep_117=False):
    require(__debug__, "Нужен Python с включёнными проверками")
    screens = layout()
    result = files.copy()
    result[GROUPS], groups = append_groups(files[GROUPS])
    result[SVR], drafts = bindings(files[SVR], files[TRENDS], profile, screens, keep_117=keep_117)
    result[SCRIPT], events = scripts(files[SCRIPT], screens, groups)
    result[PAGES_FILE] = build_pages(files[PAGES_FILE], screens, events, drafts)
    require(
        {k for k, v in result.items() if files[k] != v} == {SVR, GROUPS, SCRIPT, PAGES_FILE},
        "Должны измениться только четыре файла",
    )
    return result


def checked(path, directory):
    path = Path(path).absolute()
    for part in (path, *path.parents):
        s = part.lstat()
        kind = stat.S_ISDIR if directory or part != path else stat.S_ISREG
        require(
            kind(s.st_mode) and not getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            "Проверить тип файла или ссылку",
        )
    return path.resolve(strict=True)


def stage(project, profile, output, *, keep_117=False):
    project = checked(project, True)
    profile = checked(profile, False)
    parent = checked(output.parent, True)
    dest = parent / output.name
    require(
        (dest.name.casefold() == "kut-stand-v4-117") == keep_117,
        "Имя Kut-Stand-V4-117 используется только вместе с --keep-117",
    )
    require(
        not parent.is_relative_to(project)
        and not any(x.name.casefold() == "projects" for x in (dest, *dest.parents))
        and re.fullmatch(r"Kut-Stand-V4(?:-[a-zA-Z0-9_]+)?", dest.name)
        and not dest.exists()
        and not dest.is_symlink(),
        "Укажите новую папку Kut-Stand-V4 вне Projects",
    )
    archives = [p.name for p in project.iterdir() if p.suffix.casefold() == ".sar"]
    require(len(archives) == 1, "Нужен единственный файл SAR сохранённой копии")
    paths = [checked(project / n, False) for n in (*SOURCES_ONLY, *archives)]
    require(all(p.stat().st_size < 32 * 1024 * 1024 for p in (*paths, profile)), "Размер исходного файла")
    inputs = {p.relative_to(project).as_posix(): p.read_bytes() for p in paths}
    profile_bytes = profile.read_bytes()
    result = transform(inputs, profile_bytes, keep_117=keep_117)
    new_profile = None if keep_117 else pair_profile(profile_bytes)
    if new_profile is not None:
        require(validate(new_profile, pair=True) == 119, "Сверить профиль ввода")
    profile_dest = parent / (dest.name + "-OPC")
    require(not profile_dest.exists() and not profile_dest.is_symlink(), "Папка MBP уже занята")
    require(
        profile.read_bytes() == profile_bytes
        and all((project / k).read_bytes() == v for k, v in inputs.items()),
        "База изменилась во время расчёта",
    )
    dest.mkdir(mode=0o700)
    if new_profile is not None:
        profile_dest.mkdir(mode=0o700)
        saved = profile_dest / PAIR_PROFILE
        with saved.open("xb") as f:
            f.write(new_profile)
        require(saved.read_bytes() == new_profile, "Ошибка сверки отдельного профиля")
    for folder in ("Scripts", "Scripts/Compiled", "Reports"):
        (dest / folder).mkdir(mode=0o700)
    # Leave an interrupted copy without its entry point. Never reuse a directory.
    for key in sorted(result, key=lambda x: x == "Project.spr"):
        out = dest / key
        with out.open("xb") as f:
            f.write(result[key])
        require(out.read_bytes() == result[key], "Ошибка сверки копии")
    require(
        profile.read_bytes() == profile_bytes
        and all((project / k).read_bytes() == v for k, v in inputs.items()),
        "База изменилась во время сборки. Копию не использовать.",
    )
    if keep_117:
        print("Исходный профиль 117 не менялся. Частоты только для чтения. MBP не создавался.")
    count = sum(r["external"] for r in Layout(result[SVR]).run().records)
    print("Копия проверена. Файлов", len(result), "Внешних адресов", count, "Полей ввода", 12)
    for k in (SVR, GROUPS, SCRIPT, PAGES_FILE):
        print(k, len(result[k]), hashlib.sha256(result[k]).hexdigest()[:12])
    print("Сравнение источников пройдено. Editor и Server не запускались.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("profile", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--keep-117", action="store_true", help="Только SCADA под исходные 117 тегов каждой станции"
    )
    opts = parser.parse_args()
    stage(opts.project, opts.profile, opts.output, keep_117=opts.keep_117)

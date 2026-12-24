"""Prepare ONLY the six-curve Trends.str for offline verification in Editor 2.6.15.

Reads an existing project, never saves to it. No OPC, SQL or service access.
"""
from dataclasses import dataclass
from pathlib import Path
import argparse
import hashlib
import struct

from verify_scada_variable_metadata_native import Layout

MAIN = "UiTrend_station_001"
TITLE = "Давление, уставка и частота"
SOURCES = ("TrendPressurePVBar", "TrendPressureSPBar",
           *(f"TrendVfd{i}FreqHz" for i in range(1, 5)))
COLORS = (0xFFAA25, 0xED74FA, 0x638FFF)
BODY_SIZE = 82


def require(ok, message):
    if not ok:
        raise ValueError(message)


def encoded(text):
    data = text.encode("utf8")
    return struct.pack("<I", len(data)) + data


@dataclass(frozen=True)
class Curve:
    ident: int
    name: str
    caption: str
    body: bytes

    @property
    def variable(self):
        return struct.unpack_from("<q", self.body, 50)[0]

    @property
    def color(self):
        return struct.unpack_from("<I", self.body, 37)[0]

    def pack(self):
        return (struct.pack("<q", self.ident) + encoded(self.name) + bytes(4)
                + encoded(self.caption) + self.body)


@dataclass(frozen=True)
class Group:
    ident: int
    name: str
    title: str
    editable: int
    count_at: int
    end: int
    rows: tuple


class Trends(Layout):
    """Simple-Scada 2.6.15. Only plain trend records with no extra fields."""

    def run(self):
        self.next_id = self.scalar("q")
        self.scalar("I")  # Next group and section IDs stay unchanged.
        self.scalar("I")
        self.uids = set()
        self.groups = {}
        self.names = set()
        ids, group_ids, sections = set(), set(), set()

        def count(limit):
            n = self.scalar("I")
            require(n <= limit, "Неверное число объектов")
            return range(n)

        def unique(items, value):
            require(value not in items, "Повтор имени или номера")
            items.add(value)

        for _ in count(256):
            unique(sections, self.scalar("I"))
            self.text()
            for _ in count(256):
                ident, name, title = self.scalar("I"), self.text(), self.text()
                unique(group_ids, ident)
                unique(self.names, name.casefold())
                editable = self.scalar("B")
                require(editable in (0, 1), "Неизвестный тип группы")
                unique(self.uids, self.scalar("I"))
                start = self.pos
                rows = []
                for index in count(255):
                    key, label = self.scalar("q"), self.text()
                    unique(ids, key)
                    unique(self.names, label.casefold())
                    require(self.scalar("I") == 0, "Незнакомый формат ряда")
                    caption = self.text()
                    b = self.raw[self.pos:self.pos+BODY_SIZE]
                    self.pos += BODY_SIZE
                    require(len(b) == BODY_SIZE and b[62] == index+1 and b[63] in (0, 1)
                            and b[80] in (0, 1), "Нарушена структура ряда")
                    unique(self.uids, struct.unpack_from("<I", b, 58)[0])
                    rows.append(Curve(key, label, caption, b))
                self.groups[name] = Group(ident, name, title, editable, start, self.pos, tuple(rows))
        require(self.pos == len(self.raw), "Не разобран конец файла")
        require(0 <= self.next_id < 2**63-4 and max(ids, default=-1) < self.next_id,
                "Следующий номер ряда занят")
        return self


def resolve(tree, records, size):
    """Require exact engineering-unit channels, including the four solo F groups."""
    group = tree.groups[MAIN]
    require(group.title == TITLE and not group.editable and len(group.rows) == size,
            "Ожидалась исходная фиксированная группа станции")
    selected = []
    for name in SOURCES:
        found = [r for r in records if r["name"].casefold() == name.casefold()]
        require(len(found) == 1, f"Нужна ровно одна переменная {name}")
        v = found[0]
        require(sum(r["id"] == v["id"] for r in records) == 1 and v["id"] >= 0
                and not v["external"] and not v["offset"] and not v["scaling"],
                f"Проверить тип и привязку {name}")
        selected.append(v["id"])
    require(tuple(r.variable for r in group.rows) == tuple(selected[:size]),
            "Другая последовательность давления, уставки или частот")
    for i, ident in enumerate(selected[2:], 1):
        solo = tree.groups[f"R4TrendF{i}"]
        require(len(solo.rows) == 1 and solo.rows[0].variable == ident,
                f"Не подтверждён источник частоты ПЧ {i}")
    require(group.rows[2].caption == "Частота ПЧ 1", "Проверьте подпись ПЧ 1")
    return group, selected


def prepare(raw, variables):
    require(__debug__, "Проверки Python отключены")
    records = Layout(variables).run().records
    tree = Trends(raw).run()
    group, selected = resolve(tree, records, 3)
    base = group.rows[2]
    extra = []
    for i, color in enumerate(COLORS):
        pump = i + 2
        body = bytearray(base.body)
        # Same presentation as F1. These are editor list coordinates.
        y, = struct.unpack_from("<f", body, 4)
        struct.pack_into("<f", body, 4, y + 50*(i+1))
        struct.pack_into("<I", body, 37, color)
        # Temporary object IDs as in the offline page builders. Editor assigns
        # fresh runtime IDs on native Save. The variable IDs stay unchanged.
        struct.pack_into("<qIB", body, 50, selected[i+3], 2100004+4*i, i+4)
        extra.append(Curve(tree.next_id+i, f"OshMainHz{pump}", f"Частота ПЧ {pump}", bytes(body)))

    head = bytearray(raw[:group.end])
    struct.pack_into("<q", head, 0, tree.next_id+3)
    struct.pack_into("<I", head, group.count_at, 6)
    result = bytes(head) + b"".join(r.pack() for r in extra) + raw[group.end:]
    after = Trends(result).run()
    common, _ = resolve(after, records, 6)
    require(common.ident == group.ident and common.rows == group.rows + tuple(extra)
            and len(set(r.color for r in common.rows)) == 6, "Состав или цвета не подтверждены")
    # Reverse just the insertion and both counters. All original bytes must match.
    restored = (raw[:8] + result[8:group.count_at] + raw[group.count_at:group.count_at+4]
                + result[group.count_at+4:group.end] + result[common.end:])
    require(restored == raw, "Обнаружено побочное изменение")
    return result


def stage(project, output):
    source, dest = project.resolve(strict=True), output.resolve()
    require(source not in dest.parents and source != dest and
            all(p.name.casefold() != "projects" and not (p/"Project.spr").exists()
                for p in dest.parents), "Нужен новый каталог вне проектов")
    require(not dest.exists(), "Каталог результата уже существует")
    paths = [source / n for n in ("Trends.str", "Variables.svr")]
    require(all(p.is_file() and 0 < p.stat().st_size < 16777216 for p in paths),
            "Нужны парные Trends.str и Variables.svr")
    inputs = [p.read_bytes() for p in paths]
    data = prepare(*inputs)
    require(inputs == [p.read_bytes() for p in paths], "Исходные файлы изменились")
    dest.mkdir(mode=0o700)
    candidate = dest/"Trends.str"
    with candidate.open("xb") as f:
        f.write(data)
    saved = candidate.read_bytes()
    require(saved == data, "Файл не совпадает после сохранения")
    return hashlib.sha256(saved).hexdigest()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("new_folder", type=Path)
    args = cli.parse_args()
    try:
        digest = stage(args.source, args.new_folder)
    except (ValueError, OSError, AssertionError, KeyError, struct.error) as exc:
        cli.exit(1, "Кандидат не подтверждён. " +
                 (str(exc) if type(exc) is ValueError else type(exc).__name__) + "\n")
    print("Только отдельный файл для проверки в копии Editor. Давление, уставка, ПЧ 1–4.")
    print("SHA-256", digest)


if __name__ == "__main__":
    main()

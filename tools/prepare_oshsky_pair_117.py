"""Match a saved Kut-Stand copy to two 117-tag nodes without changing OPC or PLC logic."""

import argparse
import os
from pathlib import Path
import struct
import sys

from prepare_oshsky_pair_opc import BENCH, VERSION_TAGS, read_nodes, validate
from prepare_oshsky_trends import Layout, Trends, require
from patch_oshsky_scada_radio_reader import parse_scripts
from prepare_oshsky_da_diagnostics import write_copy

FIELD = "codex.Device1."
STAND = BENCH + ".Device1."
UNAVAILABLE = {STAND + tag for tag in VERSION_TAGS}


class Groups(Layout):
    """Collect the position of each group's record count while parsing Variables.svr."""

    def group(self, depth=0):
        # UTF-8 name (four-byte length), flags, UID, then the variable count.
        (size,) = struct.unpack_from("<I", self.raw, self.pos)
        at = self.pos + 4 + size + 1 + 4
        (count,) = struct.unpack_from("<I", self.raw, at)
        index = len(self.records)
        super().group(depth)
        for record in self.records[index : index + count]:
            record["count_at"] = at


def match_profile(raw, profile, scripts, trends):
    require(__debug__, "Нельзя отключать проверку формата")
    validate(profile)
    known = {
        node["NameInTree"] + ".Device1." + tag["NameInTree"]
        for node in read_nodes(profile)
        if node["NameInTree"] in ("codex", BENCH)
        for tag in node["device"]["tag"]
    }
    records = Groups(raw).run().records
    external = [r for r in records if r["external"]]
    items = {r["address"] for r in external}
    require(
        len(items) == len(external) == 161 and len({r["id"] for r in records}) == len(records),
        "Ожидается 161 уникальная привязка",
    )
    require(
        items - known == UNAVAILABLE
        and sum(x.startswith(FIELD) for x in items) == 117
        and sum(x.startswith(STAND) for x in items) == 44,
        "Обнаружены другие расхождения с профилем",
    )
    drop = [r for r in external if r["address"] in UNAVAILABLE]
    modules = parse_scripts(scripts)
    (diag,) = ["\n".join(m[3]) for m in modules if m[1] == "StationDiagnostics"]
    code = "\n".join(line for m in modules for line in m[3]).casefold()
    require(
        diag.count("function BenchFrequencyGate: Boolean;") == 1 and diag.count("function BenchHzKey(") == 1,
        "Неизвестная проверка режима",
    )
    gate = diag[diag.index("function BenchFrequencyGate: Boolean;") : diag.index("function BenchHzKey(")]
    require(
        "if not BenchFrequencyGate then" in diag and "Manual:=BenchFrequencyGate;" in diag,
        "Нет проверки допуска ручной частоты",
    )
    used = {curve.variable for group in Trends(trends).run().groups.values() for curve in group.rows}
    for row in drop:
        key = row["address"][len(STAND) :]
        require(
            row["name"] == "Bench" + key
            and row["name"].casefold() not in code
            and row["id"] not in used
            and row["type"] == 7
            and row["bit"] == -1,
            "Проверить использование двух переменных",
        )
        variable = {"ManualOutputsVersion": "Outputs", "ManualCodeVersion": "Code"}[key]
        require(
            f"if not BenchRead('{key}',{variable}) or ({variable}<>27110) then Exit;" in gate,
            "Не подтверждён запрет ввода при отсутствии версий",
        )
    # Keep gaps in IDs. Neither the next ID nor any surviving record may change.
    changed = bytearray(raw)
    for row in drop:
        offset = row["count_at"]
        (count,) = struct.unpack_from("<I", changed, offset)
        struct.pack_into("<I", changed, offset, count - 1)
    for row in reversed(drop):
        del changed[row["start"] : row["end"]]
    saved = Layout(changed).run().records
    expected = [raw[r["start"] : r["end"]] for r in records if r["address"] not in UNAVAILABLE]
    require(
        changed[:8] == raw[:8]
        and [changed[r["start"] : r["end"]] for r in saved] == expected
        and {r["address"] for r in saved if r["external"]} == items - UNAVAILABLE,
        "Нарушена сохранность переменных",
    )
    return bytes(changed)


def stage(project, profile, output):
    files = [project / "Variables.svr", profile, project / "Scripts/Scripts.ssc", project / "Trends.str"]
    return write_copy(project, output, files, "Variables.svr", match_profile)


def prompt():
    """Read dropped filenames in Python, never as command-shell syntax."""
    base = Path(os.environ.get("LOCALAPPDATA", ""))
    require(base.is_absolute() and base.is_dir(), "Не найдена папка локальных данных приложений")
    dest = base / "Kut-Stand-159"
    require(
        not dest.exists(),
        f"Папка уже существует. Проверьте её содержимое. Файлы сохранены без изменений. {dest}",
    )
    print("Перетащите файл в окно и нажмите Enter. Пустая строка отменяет сборку.")
    project = input("Project.spr из сохранённого Kut-Stand > ").strip().strip('"')
    if not project:
        return
    marker = Path(project)
    require(
        marker.is_absolute() and marker.name.casefold() == "project.spr" and marker.is_file(),
        "Укажите полный путь к Project.spr",
    )
    config = input("Сохранённый профиль MasterOPC с двумя узлами по 117 тегов > ").strip().strip('"')
    if not config:
        return
    profile = Path(config)
    require(
        profile.is_absolute() and profile.suffix.casefold() == ".mbp" and profile.is_file(),
        "Укажите полный путь к файлу MBP",
    )
    size = stage(marker.parent, profile, dest)
    print(dest / "Variables.svr")
    print(f"Проверено 117 + 42 адреса, {size} байт. Изменение частоты заблокировано.")
    print("Сохранён только отдельный файл. Проверяйте в неактивной копии проекта.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--prompt"]:
        try:
            prompt()
        except (EOFError, KeyboardInterrupt):
            sys.exit("Сборка прервана. Частичный результат не использовать.")
        except Exception as exc:
            sys.exit(f"Проверка не пройдена. {exc}\nЧастичный результат не использовать.")
        sys.exit(0)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("profile", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(
        "Отдельный Variables.svr. Адресов 117 + 42. Размер в байтах",
        stage(args.project, args.profile, args.output),
    )

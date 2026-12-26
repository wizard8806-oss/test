"""Add read-only DA diagnostics to the saved Kut-Stand script, only in a new offline folder."""

import argparse
from pathlib import Path
import re
import stat

from patch_oshsky_scada_radio_reader import pack, parse_scripts

HELPER = Path(__file__).resolve().parents[1] / "assets/scada/oshsky-ux-r4/OpcReadStatus.pas"
MISSING = "'Группы тегов не подтверждены'"
BENCH_CHECK = "Live:=BenchProgress(Good,Counter,SpControlSeconds);"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def add_details(text):
    """Keep both routes explicit. Never substitute data from the other station."""
    require("kutda" not in text.casefold(), "Диагностика уже установлена")
    require(
        text.count("procedure BenchPaint;") == 1
        and "Address:='Стенд.Device1.'+Tag;" in text
        and text.count(BENCH_CHECK) == 1,
        "Не найден ожидаемый код Kut-Stand",
    )
    require("Ord(S[I])" not in text, "Нужна копия после исправления разбора частоты")
    require(
        text.count(MISSING) == 1
        and re.search(r"(?i)\b\w+\.Text\s*:=\s*" + re.escape(MISSING) + r"(?=\s*(?:;|else\b|end\b))", text),
        "Не найдена однозначная строка диагностики групп",
    )
    # Insert only after the unit's constants and before either affected procedure.
    implementation = re.search(r"(?im)^implementation[ \t]*$", text)
    require(implementation, "Не найдена реализация StationDiagnostics")
    calls = min(text.index(MISSING), text.index(BENCH_CHECK))
    declarations = re.compile(r"(?im)^(?:function|procedure)\s+\w+")
    available = [m.start() for m in declarations.finditer(text, implementation.end(), calls)]
    require(available, "Не найдены процедуры StationDiagnostics")
    cut = available[-1]
    require(
        all(key in text[:cut] for key in ("ProcessOPCServer", "ProcessOPCHost")),
        "Проверить расположение объявлений OPC",
    )
    body = text[cut:].replace(MISSING, "KutDaDetails('codex.Device1.')")
    body = body.replace(
        BENCH_CHECK,
        BENCH_CHECK + "\n  if not Good then BenchStatus.Text:=KutDaDetails('Стенд.Device1.');",
    )
    return text[:cut] + HELPER.read_text("utf8").strip() + "\n\n" + body


def patch(raw):
    require(__debug__, "Нельзя отключать проверки формата")
    rows = parse_scripts(raw)
    (i,) = [i for i, row in enumerate(rows) if row[1] == "StationDiagnostics"]
    old = pack(rows[i][3])
    lines = add_details("\n".join(rows[i][3])).split("\n")
    new = pack(lines)
    require(raw.count(old) == 1 and new not in raw, "Неоднозначный модуль")
    result = raw.replace(old, new)
    rows[i] = (*rows[i][:3], lines)
    require(parse_scripts(result) == rows and result.replace(new, old) == raw, "Повреждение скриптов")
    return result


def stage(project, output):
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
        "Нужна новая личная папка вне проектов",
    )
    file = project / "Scripts/Scripts.ssc"
    for p in (project, file.parent, file):
        require(
            not p.is_symlink()
            and not (getattr(p.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
            "Ссылки не поддерживаются",
        )
    raw = file.read_bytes()
    changed = patch(raw)
    require(file.read_bytes() == raw, "Файл изменился при чтении")
    dest.mkdir(mode=0o700)
    target = dest / "Scripts.ssc"
    with target.open("xb") as out:
        out.write(changed)
    require(
        target.read_bytes() == changed and file.read_bytes() == raw, "Ошибка сверки, файл не использовать"
    )
    return len(changed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print("Проверен отдельный Scripts.ssc. Размер в байтах", stage(args.project, args.output))

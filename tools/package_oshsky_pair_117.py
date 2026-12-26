"""Package the offline 159-address builder for the office Python without py.exe or Tcl/Tk."""

import argparse
from pathlib import Path

from package_oshsky_office_switch import packed
from prepare_oshsky_pair_opc import BINDINGS

ROOT = Path(__file__).resolve().parents[1]
MODULES = (
    "_runtime",
    "build_radio_display_01",
    "patch_oshsky_scada_radio_reader",
    "prepare_oshsky_da_diagnostics",
    "prepare_oshsky_pair_117",
    "prepare_oshsky_pair_opc",
    "prepare_oshsky_trends",
    "review_masteropc_process_tags_01",
    "validate_radio_install_01",
    "verify_scada_variable_metadata_native",
)
CMD = r"""@echo off
setlocal DisableDelayedExpansion
set "PYTHON=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not exist "%PYTHON%" (
  echo Python 3.13 not found in LocalAppData. No files created.
  pause
  exit /b 1
)
"%PYTHON%" -E -S -B -X utf8 "%~dp0tools\prepare_oshsky_pair_117.py" --prompt
set "RESULT=%ERRORLEVEL%"
pause
exit /b %RESULT%
"""
GUIDE = """Кут «Ошский» и стенд. Отдельная копия таблицы переменных

Для локальной подготовки нужен установленный в профиле пользователя Python 3.13.
Если отдельная таблица уже получена, повторять сборку не нужно.
Распакуйте весь архив вне Projects. Откройте Prepare.cmd.
Перетащите в окно файл Project.spr из сохранённого Kut-Stand и нажмите Enter.
Так же укажите сохранённый рабочий MBP с двумя ветвями по 117 тегов.
Вместо перетаскивания можно вставить полное имя файла. Пустая строка отменяет работу.

Результат находится в %LOCALAPPDATA%\\Kut-Stand-159\\Variables.svr.
При ошибке не используйте частичный результат. Существующая папка не заменяется.
Сохраняются 117 адресов станции и 42 стенда. Два отсутствующих в данном MBP
признака версии нужны для ввода частоты. Ввод частоты остаётся заблокирован.
Прочие права и действия управления остаются прежними.

Проверять только в неактивной копии Kut-Stand с исправленной строкой 2266.
Не менять файлы работающего проекта. После замены только Variables.svr в копии
проверить компиляцию, сохранение и повторное открытие в Simple-Editor.
Не запускать два проекта с общим архивом. После штатного переключения
проверить журнал Simple-Server и движение своего PlcAliveCounter на каждой
станции в Client. Команд оборудованию для проверки не требуется.
"""


def kit():
    files = {
        "Prepare.cmd": CMD.replace("\n", "\r\n").encode("ascii"),
        "README.txt": GUIDE.replace("\n", "\r\n").encode("utf-8-sig"),
        BINDINGS.relative_to(ROOT).as_posix(): BINDINGS.read_bytes().replace(b"\r\n", b"\n"),
    }
    for module in MODULES:
        name = f"tools/{module}.py"
        files[name] = (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
    return packed({"Kut-Stand-159-Office/" + name: data for name, data in files.items()})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    dest = cli.parse_args().output
    data = kit()
    with dest.open("xb") as stream:
        stream.write(data)
    if dest.read_bytes() != data:
        raise SystemExit("Ошибка сверки архива")

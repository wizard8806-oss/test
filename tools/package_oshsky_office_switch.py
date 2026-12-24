"""Package generic source only. Never reads a SCADA installation or an OPC profile."""
import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipInfo


MODULES = ("oshsky_office_switch", "prepare_oshsky_office", "prepare_oshsky_trends",
           "check_oshsky_runtime_types", "review_masteropc_process_tags_01",
           "verify_scada_variable_metadata_native", "_runtime")
BUTTONS = {"01-Install.cmd": "install", "02-Open.cmd": "view", "03-Restore.cmd": "restore"}

GUIDE = """Ошский  |  MasterOPC 5.0.44 и Simple-SCADA 2.6.15

Для офиса, только в профиле владельца. Распакуйте все файлы вместе.
Установленные приложения, Python 3.13, подготовленная пара, CHECKED.txt
и резерв обоих файлов уже должны быть на этом ПК. В комплекте нет данных
объекта, паролей или программ ПЛК. Набирать команды не нужно.

До переключения
Проверьте копии в изолированных редакторах без опроса и сохранения.
Рабочий проект — oshsky_alarm7_3de532a_clean.
Стартовый профиль — oshsky_remote_control_117_r2_native.mbp.
Убедитесь, что нет других пользователей и потребителей, ожидающих команд
или повторов записи. Проверьте архив и контрольную точку до перерыва.
При сомнениях оставьте рабочую систему как есть. На время остановки
в истории возможен разрыв. Резерв двух файлов не содержит базу данных.

01-Install.cmd  |  Установка
Только в согласованный перерыв, когда Client, Editor, Simple-Server со
службой отчётов и MasterOPC уже штатно закрыты. Не завершайте процессы
принудительно. Окно Client само по себе не показывает состояние Server.
Дважды щёлкните файл и проверьте имена перед подтверждением.
Программа проверит резерв, настройки, исходники и заменит только MBP
и Trends.str. При отказе в доступе не меняйте права. Если возврат после
ошибки не подтверждён или прервалось питание, до запуска нужно сверить
оба рабочих файла с отдельным резервом. Два файла заменяются по очереди.

02-Open.cmd  |  Открытие проекта
После успешной установки и проверки возможности возобновить обмен
штатно восстановите прежние MasterOPC и Server с нужным проектом.
Сверьте отсутствие повторов записи, качество данных и работу архива.
Закройте только свой лишний Client. При свободном входе дважды щёлкните
02-Open.cmd. Он открывает один локальный Simple-Client с именем проекта.
Проверка на диске не доказывает, что сервер загрузил нужные данные.
Команды запуска служб и ввода пароля в комплект не входят.

Контроль
Время RUN и разница наработки используют четыре счётчика минут uint32.
Порядок байтов для каждого 1,0,3,2. Счётчик RUN может идти при нуле Гц.
У автосмены интервал и прошедшее время приходят в минутах по одному
регистру каждый. Период и алгоритм ПЛК сохранены.
На «Станции» нажмите на давление. Группа «Давление, уставка и частота»
должна показать фактическое давление, уставку и частоты ПЧ 1–4.
Проверьте новые архивные точки. Пропуски данных не равны нулю.

03-Restore.cmd  |  Только для возврата
При тех же условиях остановки возвращает оба прежних файла из резерва.
При неполной паре, изменениях других файлов или сомнениях в возврате
не повторяйте запуск. Сначала нужна сверка с резервом.
"""


def packed(files):
    # Store verbatim, so Windows and Linux builds can be compared without zlib dependencies.
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        for name, data in files.items():
            info = ZipInfo(name)
            info.create_system = 0
            info.external_attr = 0x20
            archive.writestr(info, data)
    return output.getvalue()


def kit():
    modules = {name + ".py": Path(__file__).with_name(name+".py").read_bytes().replace(b"\r\n", b"\n")
               for name in MODULES}
    modules["__main__.py"] = b"from oshsky_office_switch import main\nmain()\n"
    files = {"office.pyz": packed(modules), "Readme-RU.txt": GUIDE.replace("\n", "\r\n").encode("utf-8-sig")}
    for filename, action in BUTTONS.items():
        files[filename] = (
            '@echo off\r\nsetlocal DisableDelayedExpansion\r\n'
            '"%LOCALAPPDATA%\\Programs\\Python\\Python313\\python.exe" -I -S -B -X utf8 '
            f'"%~dp0office.pyz" {action}\r\nexit /b %errorlevel%\r\n'
        ).encode("ascii")
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    out = parser.add_mutually_exclusive_group(required=True)
    out.add_argument("--zip", type=Path)
    out.add_argument("--folder", type=Path)
    args = parser.parse_args()
    files = kit()
    payload = packed(files)
    if args.zip:
        with args.zip.open("xb") as stream:
            stream.write(payload)
        verified = args.zip.read_bytes() == payload
    else:
        args.folder.mkdir()
        for name, data in files.items():
            with (args.folder/name).open("xb") as stream:
                stream.write(data)
        verified = all((args.folder/name).read_bytes() == data for name, data in files.items())
    if not verified:
        raise SystemExit("File verification failed")
    print("ZIP SHA256", sha256(payload).hexdigest())
    for name, data in files.items():
        print(name, sha256(data).hexdigest())


if __name__ == "__main__":
    main()

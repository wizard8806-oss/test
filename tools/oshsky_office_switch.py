"""Office display files and a separate, guarded local Simple-Client shortcut.

No service control, OPC calls, elevation or PLC writes. The offline switch
never launches the client. The client shortcut never writes configuration.
"""
from dataclasses import dataclass
import ctypes
from io import BytesIO
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

from check_oshsky_runtime_types import Layout, nodes, read_opc
from prepare_oshsky_office import PROFILE, SOURCE, corrected_mbp, sha
from prepare_oshsky_trends import prepare, require


PROJECT = "oshsky_alarm7_3de532a_clean"
TREND = "Trends.str"
VARIABLES = "Variables.svr"
TREND_SHA = "dff009659843d28870f8979b3966473f8065a7719c438f0e8d256b13da390a03"
BUSY = {"modbusopcserver.exe", "server.exe", "client.exe", "sscrep.exe", "editor.exe"}
ROTATION = {"RotationIntervalMinutes": 2140, "RotationPhase": 2150, "RotationElapsedMinutes": 2151}


def check_rotation(mbp, variables):
    """Elapsed time and period each come from one register, independent of the double words."""
    device = read_opc(BytesIO(mbp))
    records = Layout(variables).run().records
    tags = [n for n in nodes(device) if n.get("Category") == "Teg"]
    for name, address in ROTATION.items():
        items = [n for n in tags if n.get("NameInTree") == name]
        fields = [v for v in records if v["address"] == "codex.Device1." + name]
        require(len(items) == len(fields) == 1, "Неоднозначная привязка " + name)
        tag, var = items[0], fields[0]
        expected = dict(Region="HOLDING_REGISTERS", Address=str(address), TypeInDevice="uint16",
                        Access="ReadOnly", TegCalculation="False", Enabled="True")
        require(all(tag.get(k) == value for k, value in expected.items())
                and tag.get("Type") in ("uint16", "uint32"), "Проверьте тег автосмены " + name)
        require(var["external"] == 1 and var["type"] == 7 and var["bit"] == -1
                and not var["offset"] and not var["scaling"], "Проверьте переменную SCADA " + name)


def regular(path):
    """Avoid following a redirected path or replacing a linked file."""
    for part in (path, *path.parents):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            return False
    info = path.stat()
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 < info.st_size <= 16*1024*1024


def read(path):
    require(regular(path), "Файл недоступен, имеет ссылку или недопустимый размер.")
    return path.read_bytes()


def folders(root, pattern, names):
    for folder in root.glob(pattern):
        paths = [folder / name for name in names]
        if all(p.is_file() and regular(p) for p in paths):
            yield tuple(p.read_bytes() for p in paths)


@dataclass(frozen=True)
class Pair:
    targets: tuple
    original: tuple
    prepared: tuple
    variables: Path
    variables_sha: str

    def state(self):
        require(sha(read(self.variables)) == self.variables_sha, "Изменились привязки SCADA.")
        data = tuple(read(path) for path in self.targets)
        require(data in (self.original, self.prepared),
                "В рабочей папке неизвестная или неполная пара. Замена запрещена.")
        return data == self.prepared


def locate(project, cfg, storage):
    require(__debug__ and project.name == PROJECT and cfg.name == "SERVERCFG",
            "Проверьте версию Python и папки установки.")
    svr = project / VARIABLES
    variables = read(svr)
    # Rebuild only in memory from independently saved originals. A manifest
    # alone must never authorize changes to the profile or its other buses.
    backups = [(a, b) for a, b in folders(storage, "Oshsky-Rollback-*", (PROFILE, TREND))
               if sha(a) == SOURCE and len(b) == 2650 and sha(prepare(b, variables)) == TREND_SHA]
    require(len(set(backups)) == 1, "Не найден проверенный резерв двух исходных файлов.")
    original = backups[0]
    new = (corrected_mbp(original[0], svr), prepare(original[1], variables))
    check_rotation(new[0], variables)
    require(sha(new[1]) == TREND_SHA, "Не совпал график с шестью рядами.")
    names = (TREND, VARIABLES, PROFILE, PROFILE, TREND)
    expected = [sha(data) + "  " + name for data, name in zip(
        (original[1], variables, original[0], *new), names)]
    for mbp, chart, manifest in folders(storage, "Oshsky-Office-*", (PROFILE, TREND, "CHECKED.txt")):
        if (mbp, chart) != new:
            continue
        lines = manifest.decode("utf-8-sig").splitlines()
        if len(lines) == 8 and lines[2:5] + lines[6:] == expected:
            return Pair((cfg / PROFILE, project / TREND), original, new, svr, sha(variables))
    raise ValueError("Проверенная пара и пять контрольных сумм не совпали.")


def inactive():
    """Fail closed on an incomplete inventory. Do not terminate or signal anything."""
    import csv
    tasklist = Path(os.environ["SystemRoot"]) / "System32/tasklist.exe"
    listing = subprocess.run([str(tasklist), "/FO", "CSV", "/NH"], check=True,
                             capture_output=True, timeout=12, creationflags=subprocess.CREATE_NO_WINDOW)
    rows = list(csv.reader(listing.stdout.decode("oem", errors="replace").splitlines(), strict=True))
    require(rows and not listing.stderr and all(len(row) == 5 and row[1].isdigit() for row in rows),
            "Не удалось проверить, свободна ли установка.")
    busy = sorted(BUSY.intersection(row[0].casefold() for row in rows))
    require(not busy, "Установка занята. Операция отменена.\n" + ", ".join(busy))


def client_ready():
    """Read local process and connection metadata without probing any ports."""
    install = Path(os.environ["ProgramFiles(x86)"]) / "Simple-Scada 2"
    client = install / "Client.exe"
    require(regular(client), "Не найден штатный Simple-Client.")
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    check = r"""
$ErrorActionPreference = 'Stop'
$scada = Join-Path ${env:ProgramFiles(x86)} 'Simple-Scada 2'
$opc = Join-Path $env:ProgramFiles 'MPSSoft\MasterOPC Universal Modbus Server\modbusopcserver.exe'
if (Get-Process -Name Client,Editor -ErrorAction SilentlyContinue) {exit 1}
$s = @(Get-Process -Name Server)
$o = @(Get-Process -Name modbusopcserver)
if ($s.Count -ne 1 -or $o.Count -ne 1) {exit 2}
if ($s[0].Path -ne (Join-Path $scada 'Server.exe') -or $o[0].Path -ne $opc) {exit 3}
foreach ($name in 'Client.exe','Server.exe') {
    $v = (Get-Item -LiteralPath (Join-Path $scada $name)).VersionInfo
    if ($v.FileMajorPart -ne 2 -or $v.FileMinorPart -ne 6 -or $v.FileBuildPart -ne 15) {exit 4}
}
$c = @(Get-NetTCPConnection -LocalPort 8750 -State Listen,Established)
if (!$c.Count -or @($c | Where-Object {
    $_.State -ne 'Listen' -or $_.OwningProcess -ne $s[0].Id
}).Count) {exit 5}
$m = @(Get-NetTCPConnection -RemotePort 50008 -State Established)
if ($m.Count -ne 1 -or $m[0].OwningProcess -ne $o[0].Id -or
    $m[0].RemoteAddress -notin '127.0.0.1','::1','::ffff:127.0.0.1') {exit 6}
'READY'
"""
    result = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", check],
                            capture_output=True, timeout=18, creationflags=subprocess.CREATE_NO_WINDOW)
    require(result.returncode == 0 and not result.stderr and result.stdout.strip() == b"READY",
            "Не подтверждён свободный вход в работающий Server и активный основной канал. "
            "Возможно, Client уже открыт. Новый экземпляр не запущен.")
    return client


def view(pair, confirm):
    require(pair.state(), "Исправленные файлы не установлены. Запуск прежнего проекта отменён.")
    client = client_ready()
    if not confirm("Открыть «Станцию» в Simple-Client?\n\n"
                   "Подтвердите, что на местном Server активен " + PROJECT +
                   ", архив работает, нет незавершённых команд и вход не затронет другого оператора."):
        return
    require(pair.state() and client_ready() == client, "Условия запуска изменились.")
    # The vendor parser expects literal quotes after --project-. No credentials.
    command = f'"{client}" --host-localhost:8750 --project-"{PROJECT}"'
    subprocess.Popen(command, executable=str(client), cwd=client.parent)


def replace_windows(dst, temp):
    # ReplaceFileW preserves the original ACL. Do not ignore merge failures.
    replace = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
    replace.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                        ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p]
    replace.restype = ctypes.c_int
    if not replace(str(dst), str(temp), None, 0, None, None):
        raise ctypes.WinError(ctypes.get_last_error())


def stage(path, data, cleanup):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".oshsky-", suffix=".tmp",
                                     delete=False) as stream:
        name = Path(stream.name)
        cleanup.append(name)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    require(read(name) == data, "Не удалось проверить временный файл.")
    return name


def switch(pair, install, guard=inactive, replace=replace_windows):
    """Two separate directories. Verify both writes, recover on a partial update."""
    guard()
    require(pair.state() != install, "Состояние изменилось. Операция отменена.")
    old, new = (pair.original, pair.prepared) if install else (pair.prepared, pair.original)
    cleanup = []
    try:
        incoming = [stage(p, b, cleanup) for p, b in zip(pair.targets, new)]
        outgoing = [stage(p, b, cleanup) for p, b in zip(pair.targets, old)]
        guard()
        require(pair.state() != install, "Изменились исходные файлы.")
        try:
            for i, path in enumerate(pair.targets):
                guard()
                require(read(path) == old[i] and read(incoming[i]) == new[i],
                        "Во время подготовки изменились файлы.")
                replace(path, incoming[i])
                require(read(path) == new[i], "Не удалось подтвердить замену.")
            require(pair.state() == install, "Итоговые файлы не совпали.")
        except Exception as error:
            # A failing filesystem call can have already replaced its target.
            # Do not overwrite unrelated concurrent edits or an active installation.
            try:
                for i in reversed(range(2)):
                    path = pair.targets[i]
                    if read(path) == new[i]:
                        guard()
                        require(read(outgoing[i]) == old[i], "Нарушен резерв.")
                        replace(path, outgoing[i])
                require(pair.state() != install, "Не подтверждён возврат.")
            except Exception as rollback:
                raise RuntimeError("Возврат не подтверждён. Не запускайте систему до сверки "
                                   "обоих файлов с отдельным резервом.") from rollback
            raise RuntimeError("Операция отменена. Оба прежних файла проверены.") from error
    finally:
        for tmp in cleanup:
            tmp.unlink(missing_ok=True)


def local_pair():
    project = Path.home() / "Documents/Simple-Scada 2/Projects" / PROJECT
    cfg = Path(os.environ["PROGRAMDATA"]) / "InSAT/MasterOPC Universal Modbus Server/SERVERCFG"
    storage = Path(os.environ["LOCALAPPDATA"])
    for path in (project, cfg, storage):
        require(path.is_absolute() and ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) == 3,
                "Нужна локальная установка на фиксированном диске.")
    return locate(project, cfg, storage)


def reason(exc):
    if type(exc) in (ValueError, RuntimeError):
        return str(exc)
    if isinstance(exc, OSError):
        return "Ошибка доступа к файлу или процессу. Код " + str(getattr(exc, "winerror", exc.errno))
    return "Не пройдена проверка формата. " + type(exc).__name__


def main():
    if os.name != "nt" or sys.argv[1:] not in (["install"], ["restore"], ["view"], ["verify"]) or not __debug__:
        raise SystemExit("Нужен обычный запуск в Windows с одной известной операцией.")
    action = sys.argv[1]
    if action == "verify":
        try:
            installed = local_pair().state()
        except Exception as exc:
            raise SystemExit(reason(exc)) from None
        print("Пара, резерв, четыре счётчика, три поля ротации и шесть кривых проверены.")
        print("На диске исправленная пара." if installed else "На диске исходная пара.")
        return

    message_box = ctypes.windll.user32.MessageBoxW

    def message(text, flags):
        return message_box(None, text, "Ошский · Наработка и график", flags)

    def confirm(text):
        return message(text, 0x124) == 6  # MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2

    try:
        if action != "view":
            inactive()
        pair = local_pair()
        if action == "view":
            view(pair, confirm)
            return
        install = action == "install"
        if pair.state() == install:
            message("Выбранная пара уже на диске. Изменений нет.", 0x40)
            return
        label = "Установить исправленную пару" if install else "Вернуть прежнюю пару из резерва"
        detail = ("Четыре счётчика минут и общий график давления, уставки и частот ПЧ 1–4."
                  if install else "Вернутся прежний порядок слов и график с одной частотой.")
        if not confirm(f"{label}?\n\n{PROJECT}\n{PROFILE}\n{TREND}\n\n{detail}\n\n"
            "Подтвердите только в согласованное время, после проверки копий в редакторах, "
            "остановки обмена и проверки очереди записей и архива.\n"
            "Программа не запускает службы, опрос и оборудование."):
            return
        require(local_pair() == pair, "Изменился комплект или резерв.")
        switch(pair, install)
        message(("Исправленные файлы установлены." if install else "Исходные файлы восстановлены.") +
                "\nОба файла проверены на диске. Проект не запускался.", 0x40)
    except Exception as exc:
        message(reason(exc), 0x10)
        raise SystemExit(1)


if __name__ == "__main__":
    main()

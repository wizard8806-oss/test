"""One visible, local observation after the 29 December memory upgrade."""
from datetime import datetime
import hashlib
import os
from pathlib import Path
import shutil
import sys
import threading
import time


ROOT = Path(__file__).resolve().parent
START = datetime(2026, 12, 29, 16, 52)
END = datetime(2026, 12, 29, 22)
DIRECTORY = "Oshsky-AfterRAM-29"
MODULES = {
    "oshsky_night_log.py": "414cc6cafaa9ea2b68f0e603951412110984eb16bd43901c32781e150650d2dc",
    "oshsky_pair_tcp_watch.py": "82e28a816357e7584b176531b962d50ced096f3c3bdcbff214a81ca6c0810a29",
}


def counters(path, column, since, now):
    """Only complete post-start rows. A repeated counter isn't a heartbeat."""
    try:
        with path.open("rb") as stream:
            stream.seek(max(0, os.fstat(stream.fileno()).st_size - 32768))
            lines = stream.read(32768).splitlines(keepends=True)[1:]
    except OSError:
        return []
    result = []
    for line in lines:
        if not line.endswith(b"\n"):
            continue
        row = line.rstrip().split(b";")
        if len(row) <= column or not row[column].isdigit():
            continue
        stamp = datetime.fromisoformat(row[0].decode("ascii"))
        value = int(row[column])
        if since <= stamp <= now and (not result or (stamp > result[-1][0] and value != result[-1][1])):
            result.append((stamp, value))
    return result[-2:]


def describe(rows, now):
    if not rows:
        return "ожидаю данные"
    stamp, value = rows[-1]
    seconds = int((now - stamp).total_seconds())
    state = "пауза" if seconds >= 15 else ("идёт" if len(rows) == 2 else "первый отсчёт")
    return f"{state} · {value} · {seconds} с назад"


def record(name, func, *args, **kwargs):
    try:
        func(*args, **kwargs)
    except (Exception, SystemExit) as exc:
        print(name, "· ошибка", type(exc).__name__, getattr(exc, "winerror", "") or "", flush=True)
    finally:
        print(name, "· запись завершена", flush=True)


def main():
    if os.name != "nt" or len(sys.argv) != 1:
        raise SystemExit("Откройте Monitor.cmd на офисном ПК.")
    for name, expected in MODULES.items():
        if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != expected:
            raise SystemExit("Состав комплекта изменён. Запись не запущена.")
    sys.path.append(str(ROOT))
    import oshsky_night_log as log
    import oshsky_pair_tcp_watch as tcp

    observe(log, tcp, Path(os.environ["PROGRAMDATA"]), Path(os.environ["LOCALAPPDATA"]))


def observe(log, tcp, source, home, *, night=None):
    begin, end = (night.start, night.end) if night else (START, END)
    started = datetime.now()
    if not begin <= started < end:
        raise SystemExit(f"Вне интервала записи до {end:%d.%m %H:%M} по времени ПК.")
    journal = source / "InSAT/MasterOPC Universal Modbus Server/SERVERLOGS/Server.log"
    radio = source / "Automatika/Station50008/radio.txt"
    log.shared_tail(journal)  # Fail before reserving the new directory.
    base = home / (night.directory if night else DIRECTORY)
    if shutil.disk_usage(base.parent).free < 512 * 1024 * 1024:
        raise SystemExit("Недостаточно места для записи.")
    base.mkdir()  # Refuse to overwrite a previous recording or run twice.
    day = base / (night.day if night else tcp.DAY)
    deadline = time.monotonic() + (end - started).total_seconds()
    reader = threading.Thread(target=record, args=("Журнал", log.run, journal, day),
                              kwargs=dict(compare=True, day29=night is None, radio=radio, night=night))
    pairs = None
    print(f"Только наблюдение до {end:%H:%M}. Оставьте окно открытым. Остановить Ctrl+C.", flush=True)
    reader.start()
    try:
        while reader.is_alive() and time.monotonic() < deadline and datetime.now() < end:
            reader.join(8)
            now = datetime.now()
            kut = counters(day / "Station.csv", 15, started, now)
            bench = counters(day / "Bench.csv", 1, started, now)
            if (pairs is None and reader.is_alive() and len(kut) == len(bench) == 2 and
                    all((now - rows[-1][0]).total_seconds() < 15 for rows in (kut, bench))):
                try:
                    tcp.Watch(tcp.snapshot())
                except (OSError, ValueError):
                    pass  # Both established local pairs are required for a baseline.
                else:
                    pairs = threading.Thread(target=record, args=("TCP", tcp.run, base, True),
                                             kwargs=dict(night=night))
                    pairs.start()
            status = "ожидание" if pairs is None else ("запись" if pairs.is_alive() else "завершено")
            print(f"{now:%H:%M:%S}   Ошский · {describe(kut, now)}   "
                  f"Стенд · {describe(bench, now)}   TCP · {status}", flush=True)
    except KeyboardInterrupt:
        print("Завершаю запись.")
    finally:
        # Only the marker in this new directory, never the previous session.
        if not day.exists() and reader.is_alive():
            reader.join(2)
        if day.is_dir() and not day.is_symlink() and not day.is_junction():
            (day / "STOP").touch(exist_ok=True)
        reader.join()
        if pairs is not None:
            pairs.join()


if __name__ == "__main__":
    try:
        main()
    except FileExistsError:
        sys.exit("Папка записи уже есть. Повторный запуск исключён.")
    except FileNotFoundError:
        sys.exit("Нет файла комплекта или журнала MasterOPC. Проверьте запуск опроса.")
    except OSError as exc:
        sys.exit(f"Запись недоступна · код {getattr(exc, 'winerror', None) or exc.errno}")

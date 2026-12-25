"""A bounded, passive second copy of measurements from an existing MasterOPC log.

No network, database, OPC or serial connection. No configuration edits. Times
are naive local Windows log times. Independent replies keep separate timestamps.
"""
import csv
import ctypes
from datetime import datetime, timedelta
import os
from pathlib import Path
import re
import shutil
import sys
import time
from contextlib import nullcontext


END = datetime(2026, 12, 25, 8)
START = END - timedelta(hours=8)
NOON = END + timedelta(hours=4)
LIMIT = 512 * 1024
LINE = re.compile(rb"^\[(.{23})\].*?codex::Device1:.*? (Tx|Rx): \[(\d+)\] (.*)")
FORMAT = "%d-%m-%Y %H:%M:%S.%f"
FIELDS = (
    "Время ПК", "Блок", "Давление, бар", "Уставка, бар",
    *(f"ПЧ {n}, Гц" for n in range(1, 5)), *(f"Качество {n}" for n in range(1, 5)),
    "Ведущий", "Маска RUN", "Источник исправен", "Счётчик ПЛК", "Счётчик ПЧ",
    "Ротация, мин", "Период, мин", "Фаза", "Карта", "Схема",
)


def shared_tail(path):
    """Read a bounded suffix, permitting the writer to rename, truncate or delete."""
    import msvcrt
    from ctypes import wintypes as wt
    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    create = dll.CreateFileW
    create.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p,
                       wt.DWORD, wt.DWORD, wt.HANDLE]
    create.restype = wt.HANDLE
    handle = create(str(path), 0x80000000, 7, None, 3, 0x80, None)
    if handle == wt.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except Exception:
        dll.CloseHandle(wt.HANDLE(handle))
        raise
    with os.fdopen(fd, "rb") as stream:
        length = stream.seek(0, 2)
        stream.seek(max(0, length - LIMIT))
        value = stream.read(min(length, LIMIT))
    return value.partition(b"\n")[2] if length > LIMIT else value


def crc16(data):
    value = 0xFFFF
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0xA001 if value & 1 else 0)
    return value


def replies(snapshot):
    tx = None
    for line in snapshot.splitlines(keepends=True):
        if not line.endswith(b"\n") or b"codex:" not in line:
            continue
        if b" ERR " in line:
            tx = None
            continue
        if b"Tx:" not in line and b"Rx:" not in line:
            continue
        pending, tx = tx, None
        match = LINE.match(line) if len(line) <= 2048 else None
        if not match:
            continue
        stamp, direction, length, text = match.groups()
        try:
            moment = datetime.strptime(stamp.decode("ascii"), FORMAT)
            data = bytes.fromhex(text.decode("ascii"))
        except ValueError:
            continue
        if len(data) != int(length) or data[:2] != b"\x01\x03" or not 5 <= len(data) <= 255 or crc16(data):
            continue
        if direction == b"Tx":
            if len(data) == 8:
                count = int.from_bytes(data[4:6], "big")
                if 1 <= count <= 125:
                    tx = moment, int.from_bytes(data[2:4], "big"), count
        elif pending:
            sent, address, count = pending
            if (len(data) == count * 2 + 5 and data[2] == count * 2
                    and 0 <= (moment - sent).total_seconds() <= 10):
                yield moment, {address+i: int.from_bytes(data[3+2*i:5+2*i], "big") for i in range(count)}


def samples(words):
    # The OPC117 poll splits the fourth counter from the first three.
    for pump in range(1, 5):
        start = 2198 + 2*pump
        if start in words and start+1 in words:
            yield "RUN", [pump, words[start] + 65536 * words[start+1]]
    if 2302 in words and 2303 in words:
        yield "Станция", {2: words[2302] / 100 if words[2303] == 1 else None,
                          12: words.get(2304), 13: words.get(2306), 14: words[2303]}
    if 2360 in words:
        yield "Уставка", {3: words[2360] / 100}
    if 2500 in words and 2513 in words:
        drives = {16: words[2508]}
        for i in range(4):
            q = words[2510+i]
            drives[8+i] = q
            if q in (1, 2) and words[2509] == 27401:
                drives[4+i] = words[2500+i] / 10
        yield "Приводы", drives
    if 2151 in words:
        yield "Автосмена", {17: words[2151], 18: words.get(2140), 19: words.get(2150)}
    for address, column, label in ((2554, 20, "Карта"), (2329, 21, "Схема"), (2840, 15, "Связь")):
        if address in words:
            yield label, {column: words[address]}


class Capture:
    def __init__(self, station, hours, start=START-timedelta(minutes=5), end=END):
        self.start, self.end = start, end
        self.station = csv.writer(station, delimiter=";")
        self.hours = csv.writer(hours, delimiter=";")
        self.station.writerow(FIELDS)
        self.hours.writerow(("Время ПК", "Насос", "Минуты RUN", "Целые часы", "Остаток минут"))
        self.latest = {}

    def append(self, data, now):
        count = 0
        for stamp, words in replies(data):
            if not self.start <= stamp < self.end or stamp > now:
                continue
            for label, values in samples(words):
                key = (label, values[0]) if label == "RUN" else label
                if stamp <= self.latest.get(key, datetime.min):
                    continue
                self.latest[key] = stamp
                at = stamp.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                if label == "RUN":
                    self.hours.writerow((at, *values, *divmod(values[1], 60)))
                else:
                    row = [at, label] + [None] * (len(FIELDS)-2)
                    for index, value in values.items():
                        row[index] = str(value).replace(".", ",") if isinstance(value, float) else value
                    self.station.writerow(row)
                count += 1
        return count


class Link:
    """Keep only times, directions, lengths and frame checks from this node."""
    def __init__(self, stream):
        self.writer = csv.writer(stream, delimiter=";")
        self.writer.writerow(("Время ПК", "Событие", "Байт", "CRC"))
        self.latest = None
        self.seen = 0

    def append(self, data, now):
        # Several messages can share one millisecond, including multiple errors.
        previous, skip = self.latest, self.seen
        for line in data.splitlines(keepends=True):
            if (not line.endswith(b"\n") or len(line) > 2048
                    or b"codex:" not in line or not line.startswith(b"[")):
                continue
            try:
                stamp = datetime.strptime(line[1:24].decode("ascii"), FORMAT)
            except ValueError:
                continue
            if not END <= stamp < NOON or stamp > now:
                continue
            length = check = ""
            match = LINE.match(line)
            if b" ERR " in line:
                event = "ERR"
            elif match:
                event = match[2].decode("ascii")
                try:
                    packet = bytes.fromhex(match[4].decode("ascii"))
                    length = len(packet)
                    check = ("OK" if length == int(match[3]) and 5 <= length <= 255
                             and crc16(packet) == 0 else "INVALID")
                except ValueError:
                    check = "INVALID"
            else:
                continue
            if self.latest is not None and stamp < self.latest:
                continue
            if stamp == previous and skip:
                skip -= 1
                continue
            self.seen = self.seen + 1 if stamp == self.latest else 1
            self.latest = stamp
            self.writer.writerow((stamp.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3], event, length, check))


def run(log, folder, *, morning=False):
    start, end = (END, NOON) if morning else (START, END)
    now = datetime.now()
    if not start <= now < end:
        raise SystemExit("Вне интервала записи")
    deadline = time.monotonic() + (end-now).total_seconds()
    data = shared_tail(log)
    stamps = [stamp for stamp, _ in replies(data) if 0 <= (now-stamp).total_seconds() < 60]
    if not stamps:
        raise SystemExit("Нет свежих пар чтения в журнале")
    if shutil.disk_usage(folder.parent).free < 256*1024*1024:
        raise SystemExit("Мало свободного места")
    if folder.exists():
        raise SystemExit("Каталог результатов уже существует")
    folder.mkdir()
    with (folder/"Station.csv").open("x", encoding="utf-8-sig", newline="") as station, \
         (folder/"Hours.csv").open("x", encoding="utf-8-sig", newline="") as hours, \
         ((folder/"Link.csv").open("x", encoding="utf-8-sig", newline="")
          if morning else nullcontext()) as trace:
        report = Capture(station, hours, start if morning else start-timedelta(minutes=5), end)
        link = Link(trace) if trace else None
        while datetime.now() < end and time.monotonic() < deadline:
            report.append(data, datetime.now())
            station.flush()
            hours.flush()
            if link and trace.tell() < 24*1024*1024:
                link.append(data, datetime.now())
                trace.flush()
            if ((folder/"STOP").exists() or max(station.tell(), hours.tell()) > 24*1024*1024
                    or shutil.disk_usage(folder).free < 256*1024*1024):
                break
            time.sleep(min(8, max(0, deadline-time.monotonic())))
            if datetime.now() >= end or (folder/"STOP").exists():
                break
            try:
                data = shared_tail(log)
            except OSError:
                # No data is generated during log rotation or a gap.
                data = b""


if __name__ == "__main__":
    if os.name != "nt":
        raise SystemExit("Нужен Windows")
    if sys.argv[1:] not in ([], ["--morning"]):
        raise SystemExit("Допускается только --morning")
    base = Path(os.environ["PROGRAMDATA"]) / "InSAT/MasterOPC Universal Modbus Server"
    morning = sys.argv[1:] == ["--morning"]
    name = "Oshsky-Morning-25" if morning else "Oshsky-Night-25"
    run(base/"SERVERLOGS/Server.log", Path(__file__).parent/name, morning=morning)

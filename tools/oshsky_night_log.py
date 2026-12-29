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
SECOND_START = datetime(2026, 12, 25, 19)
SECOND_END = datetime(2026, 12, 26, 8)
COMPARE_START = datetime(2026, 12, 28, 20)
COMPARE_END = datetime(2026, 12, 29, 8)
DAY29_END = datetime(2026, 12, 29, 22)
PUMP2 = (2300, 2301, 2302, 2303, 2304, 2306, 2307, 2308, 2360, 2501, 2505, 2508,
         2509, 2511, 2808, 2809, 2810, 2811, 2814, 2840, 2850, 2851, 2852, 2854,
         2856, 2550, 2551, 2554)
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
    def __init__(self, station, hours, start=START-timedelta(minutes=5), end=END, *, mode=False, pump=None):
        self.start, self.end = start, end
        self.mode = mode
        self.station = csv.writer(station, delimiter=";")
        self.hours = csv.writer(hours, delimiter=";")
        self.fields = FIELDS + (("Режим ПЛК",) if mode else ())
        self.station.writerow(self.fields)
        self.hours.writerow(("Время ПК", "Насос", "Минуты RUN", "Целые часы", "Остаток минут"))
        self.pump = csv.writer(pump, delimiter=";") if pump else None
        if self.pump:
            self.pump.writerow(("Time Mode Reason PV OK Leader RUN Group Source SP Hz2 A2 Tick Version Q2 "
                                "State Fault Fref Fout Iout PLC SPv SPdrive SPval SPerr SPflags AL AH Map").split())
        self.latest = {}

    def append(self, data, now):
        count = 0
        for stamp, words in replies(data):
            if not self.start <= stamp < self.end or stamp > now:
                continue
            if self.pump:
                first = next((k for k in PUMP2 if k in words), None)
                if first is not None and stamp > self.latest.get(first, datetime.min):
                    self.latest[first] = stamp
                    self.pump.writerow((stamp.isoformat(" ", timespec="milliseconds"), *(words.get(k) for k in PUMP2)))
            blocks = list(samples(words))
            if self.mode and 2300 in words:
                # No inference from RUN. R2300 may arrive in a different reply.
                station = next((v for k, v in blocks if k == "Станция"), None)
                if station is None:
                    blocks.append(("Режим", {len(FIELDS): words[2300]}))
                else:
                    station[len(FIELDS)] = words[2300]
            for label, values in blocks:
                key = (label, values[0]) if label == "RUN" else label
                if stamp <= self.latest.get(key, datetime.min):
                    continue
                self.latest[key] = stamp
                at = stamp.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                if label == "RUN":
                    self.hours.writerow((at, *values, *divmod(values[1], 60)))
                else:
                    row = [at, label] + [None] * (len(self.fields)-2)
                    for index, value in values.items():
                        row[index] = str(value).replace(".", ",") if isinstance(value, float) else value
                    self.station.writerow(row)
                count += 1
        return count


class Recovery:
    """Record one-byte events and observed Tx-to-Tx times after errors, never frame contents."""
    def __init__(self, stream, branch):
        self.writer = csv.writer(stream, delimiter=";")
        self.branch = branch
        self.tx = self.error = None

    def event(self, t, kind, length, check, single):
        if kind == "Tx":
            valid = length == 8 and check == "OK"
            if valid and self.tx and self.error:
                gap = round((t - self.tx).total_seconds() * 1000)
                since_err = round((t - self.error).total_seconds() * 1000)
                band = next((s for s in (1, 3, 10) if s * 1000 <= gap < (s + 1) * 1000), "other")
                self.writer.writerow((t.isoformat(" ", timespec="milliseconds"), self.branch,
                                      "next_tx", gap, since_err, band))
            self.tx = t if valid else None
            self.error = None
        elif kind == "ERR":
            self.error = self.error or t
        elif kind == "Rx" and length == 1:
            self.writer.writerow((t.isoformat(" ", timespec="milliseconds"), self.branch, single, "", "", ""))
        elif kind == "Rx" and check == "OK":
            self.tx = self.error = None


class Link:
    """Keep only times, directions, lengths and frame checks from this node."""
    def __init__(self, stream, start=END, end=NOON, recovery=None):
        self.start, self.end = start, end
        self.recovery = recovery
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
            if not self.start <= stamp < self.end or stamp > now:
                continue
            length = check = ""
            single = "single_unknown"
            match = LINE.match(line)
            if b" ERR " in line:
                event = "ERR"
            elif match:
                event = match[2].decode("ascii")
                try:
                    packet = bytes.fromhex(match[4].decode("ascii"))
                    length = len(packet)
                    if length == int(match[3]) == 1:
                        single = "single_zero" if packet == b"\0" else "single_nonzero"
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
            if self.recovery:
                self.recovery.event(stamp, event, length, check, single)


def radio_sample(raw, epoch):
    """Independent Radio03 publication. Never export run ID, paths or raw text."""
    missing = ("INVALID",) + ("",)*7
    if raw is None:
        return ("UNREADABLE",) + missing[1:]
    if len(raw) > 512 or not raw.endswith(b"\n"):
        return missing
    lines = raw.splitlines()
    if (len(lines) != 10 or lines[:2] != [b"ARADIO1", b"SERVICE"]
            or not re.fullmatch(rb"[0-9a-fA-F]{32}", lines[2])
            or any(not re.fullmatch(rb"-?[0-9]{1,12}", s) for s in lines[3:])):
        return missing
    seq, published, sampled, state, signal, rat, mv = map(int, lines[3:])
    if (seq < 1 or not 0 < published <= epoch+2 or not 0 <= state <= 5
            or not 0 <= sampled <= published):
        return missing
    if state == 0 and (not sampled or not (0 <= signal <= 32 or signal == 99)
                       or not 0 <= rat <= 255 or not 0 <= mv <= 4294967295):
        return missing
    if state and (sampled, signal, rat, mv) != (0, -1, -1, -1):
        return missing
    status = ("STALE_PUBLICATION" if epoch-published > 20 else "ERROR" if state
              else "STALE_SAMPLE" if epoch-sampled > 15 else "OK")
    values = (signal, rat, mv) if status == "OK" else ("", "", "")
    return (status, seq, published, sampled or "", state, *values)


def bench_only(data):
    # Reuse the same frame validator, with an independent state for the control branch.
    result = []
    names = [b" " + "Стенд:".encode(enc) for enc in ("cp1251", "utf-8")]
    for row in data.splitlines(keepends=True):
        if row.endswith(b"\n") and b"codex:" not in row:
            for name in names:
                if name in row:
                    result.append(row.replace(name, b" codex:", 1))
                    break
    return b"".join(result)


def run(log, folder, *, morning=False, radio=None, compare=False, day29=False, night=None):
    second = radio is not None
    if (second and morning) or (compare and not second) or (day29 and not compare) or (night and (day29 or not compare)):
        raise ValueError("Выберите один интервал")
    start, end = (END, NOON) if morning else (START, END)
    if second:
        start, end = SECOND_START, SECOND_END
    if compare:
        start, end = (COMPARE_END, DAY29_END) if day29 else (COMPARE_START, COMPARE_END)
    if night:
        start, end = night.start, night.end
    now = datetime.now()
    if not start <= now < end:
        raise SystemExit("Вне интервала записи")
    deadline = time.monotonic() + (end-now).total_seconds()
    data = shared_tail(log)
    stamps = [stamp for stamp, _ in replies(data) if 0 <= (now-stamp).total_seconds() < 60]
    if not stamps and not compare:
        raise SystemExit("Нет свежих пар чтения в журнале")
    if shutil.disk_usage(folder.parent).free < 256*1024*1024:
        raise SystemExit("Мало свободного места")
    if folder.exists() or folder.is_symlink():
        raise SystemExit("Каталог результатов уже существует")
    folder.mkdir()
    def optional(name):
        return (folder / name).open("x", encoding="utf-8-sig", newline="") if compare else nullcontext()

    with optional("Pump2.csv") as pump, optional("Bench.csv") as control, \
         optional("BenchLink.csv") as bl, optional("Recovery.csv") as recovery, \
         (folder/"Station.csv").open("x", encoding="utf-8-sig", newline="") as station, \
         (folder/"Hours.csv").open("x", encoding="utf-8-sig", newline="") as hours, \
         ((folder/"Link.csv").open("x", encoding="utf-8-sig", newline="")
          if morning or second else nullcontext()) as trace, \
         ((folder/"Service.csv").open("x", encoding="utf-8-sig", newline="")
          if second else nullcontext()) as service:
        # Ignore buffered lines from before the actual start of the second test.
        if compare:
            # A bounded overlap is needed to verify the handover to this recorder.
            start = max(start, now - timedelta(minutes=2))
            csv.writer(recovery, delimiter=";").writerow(("Time", "Branch", "Event", "TxMs", "FirstErrMs", "Band"))
            bench = csv.writer(control, delimiter=";")
            bench.writerow(("Time", "PLC"))
            last = datetime.min
            other = Link(bl, start, end, Recovery(recovery, "bench"))
        elif second:
            start = now
        report = Capture(station, hours, start if trace else start-timedelta(minutes=5),
                         end, mode=second, pump=pump)
        extra = Recovery(recovery, "kut") if compare else None
        link = Link(trace, start, end, extra) if trace else None
        if service:
            writer = csv.writer(service, delimiter=";")
            writer.writerow(("Время ПК", "Чтение Server.log", "SERVICE", "Номер", "Публикация Unix",
                             "Измерение Unix", "Код", "CSQ", "RAT", "Питание мВ"))
        log_status = "READ"
        while datetime.now() < end and time.monotonic() < deadline:
            now = datetime.now()
            report.append(data, now)
            if compare:
                sub = bench_only(data)
                other.append(sub, now)
                for stamp, words in replies(sub):
                    if 2840 in words and start <= stamp < end and last < stamp <= now:
                        bench.writerow((stamp.isoformat(" ", timespec="milliseconds"), words[2840]))
                        last = stamp
                control.flush()
                bl.flush()
                pump.flush()
            station.flush()
            hours.flush()
            if link and trace.tell() < (64 if second else 24)*1024*1024:
                link.append(data, now)
                trace.flush()
            if compare:
                recovery.flush()
                if (max(trace.tell(), bl.tell()) >= 64*1024*1024 or pump.tell() > 24*1024*1024
                        or max(control.tell(), recovery.tell()) > 8*1024*1024):
                    break
            if ((folder/"STOP").exists() or max(station.tell(), hours.tell()) > 24*1024*1024
                    or shutil.disk_usage(folder).free < 256*1024*1024):
                break
            # The SERVICE snapshot is replaced, whereas Server.log retains
            # earlier frames. Read the tiny file four times per log pass.
            for i in range(4 if service else 1):
                if service:
                    try:
                        raw = shared_tail(radio)
                    except OSError:
                        raw = None
                    observed = datetime.now()
                    if not start <= observed < end:
                        return
                    writer.writerow((observed.isoformat(" ", timespec="milliseconds"),
                                     log_status if i == 0 else "",
                                     *radio_sample(raw, int(observed.timestamp()))))
                    service.flush()
                time.sleep(min(2 if service else 8, max(0, deadline-time.monotonic())))
                if datetime.now() >= end or time.monotonic() >= deadline or (folder/"STOP").exists():
                    return
            try:
                data = shared_tail(log)
                log_status = "READ" if data else "EMPTY"
            except OSError:
                # No data is generated during log rotation or a gap.
                data = b""
                log_status = "UNREADABLE"
            if compare and not data:
                for item in (link.recovery, other.recovery):
                    item.tx = item.error = None


if __name__ == "__main__":
    if os.name != "nt":
        raise SystemExit("Нужен Windows")
    if sys.argv[1:] not in ([], ["--morning"], ["--second-night"], ["--compare"], ["--day-29"]):
        raise SystemExit("Допускается только --morning, --second-night, --compare или --day-29")
    base = Path(os.environ["PROGRAMDATA"]) / "InSAT/MasterOPC Universal Modbus Server"
    morning = sys.argv[1:] == ["--morning"]
    second = sys.argv[1:] == ["--second-night"]
    name = "Oshsky-Morning-25" if morning else "Oshsky-Night-25"
    radio = None
    day29 = sys.argv[1:] == ["--day-29"]
    compare = day29 or sys.argv[1:] == ["--compare"]
    if second or compare:
        name = "Oshsky-Pair-Pump2-28N" if compare else "Oshsky-Night-26"
        radio = Path(os.environ["PROGRAMDATA"])/"Automatika/Station50008/radio.txt"
    if day29:
        name = "Oshsky-Pair-Pump2-29D"
    run(base/"SERVERLOGS/Server.log", Path(__file__).parent/name, morning=morning,
        radio=radio, compare=compare, day29=day29)

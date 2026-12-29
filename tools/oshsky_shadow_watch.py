"""Bounded, visible analysis of the existing 29 December office log.

No ports or application automation. Windows are independent and overlap.
The per-request event key is (branch, sent, first). Keep its latest verdict.
"""
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import sys
import time

if __name__ == "__main__":
    sys.path.append(str(Path(__file__).resolve().parent))
from oshsky_gateway_lab.trace_check import both
from oshsky_night_log import shared_tail


START = datetime(2026, 12, 29, 19, 46, 28, 397000)
END = datetime(2026, 12, 29, 22)
OUTPUT = "Oshsky-FC03-29"


class Observer:
    def __init__(self, start=START):
        self.start = start
        self.seen = {}

    def window(self, raw, at):
        # Do not let a line currently being written end a pending attempt.
        end = raw.rfind(b"\n") + 1
        events = {}
        counts = both(raw[:end], events)
        changes = []
        for name, rows in events.items():
            for row in rows:
                if not self.start <= datetime.fromisoformat(row["sent"]) <= at:
                    continue
                key = (name, row["sent"], row["first"])
                if self.seen.get(key) == row:
                    continue
                # A broken or rotated suffix must never demote a final verdict.
                if key in self.seen and self.seen[key]["result"] != "end_of_window":
                    continue
                self.seen[key] = row
                changes.append(dict(branch=name, **row))
        return dict(at=at.isoformat(timespec="milliseconds"), window=counts,
                    updates=changes, distinct=len(self.seen))


def watch(journal, home, *, read=shared_tail, now=datetime.now,
          clock=time.monotonic, sleep=time.sleep, night=None):
    begin, end = (night.start, night.end) if night else (START, END)
    start = now()
    if not begin <= start < end:
        raise SystemExit(f"Вне интервала наблюдения до {end:%d.%m %H:%M} по часам ПК.")
    deadline = clock() + (end - start).total_seconds()
    observer = Observer(begin)
    first = observer.window(read(journal), now())
    if not any(s.get("reads") for s in first["window"].values()):
        raise SystemExit("В первом срезе не видно запросов FC03.")
    reserve = 256 * 1024 * 1024
    if shutil.disk_usage(home).free < reserve:
        raise SystemExit("Недостаточно места.")
    folder = home / (night.shadow if night else OUTPUT)
    folder.mkdir()  # no overwrite, no concurrent second observer
    print(f"FC03 · только анализ журнала до {end:%H:%M} · выход Ctrl+C", flush=True)
    with (folder / "windows.jsonl").open("x", encoding="utf-8") as out:
        row = first
        while clock() < deadline and start <= now() < end:
            if ((folder / "STOP").exists() or out.tell() >= 4 * 1024 * 1024
                    or len(observer.seen) >= 4096 or shutil.disk_usage(home).free < reserve):
                break
            out.write(json.dumps(row, separators=(",", ":")) + "\n")
            out.flush()
            print(row["at"][11:19], "· событий с нулём", row["distinct"], flush=True)
            sleep(min(10, max(0, deadline - clock())))
            if clock() >= deadline or not start <= now() < end or (folder / "STOP").exists():
                break
            row = observer.window(read(journal), now())


if __name__ == "__main__":
    if os.name != "nt" or len(sys.argv) != 1:
        raise SystemExit("Только для отдельного наблюдения на офисном ПК.")
    try:
        watch(Path(os.environ["PROGRAMDATA"]) /
              "InSAT/MasterOPC Universal Modbus Server/SERVERLOGS/Server.log",
              Path(os.environ["LOCALAPPDATA"]))
    except KeyboardInterrupt:
        print("Наблюдение за ответами завершено.")
    except OSError as exc:
        sys.exit(f"Наблюдение завершено · {type(exc).__name__} · код {exc.errno}")

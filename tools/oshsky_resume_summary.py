"""Read only completed rows of the post-upgrade recorder. No uploads or device access."""
from datetime import datetime
from itertools import pairwise
import os
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.append(str(Path(__file__).resolve().parent))
from oshsky_link_windows import read, summary


def free_memory():
    """A local snapshot under the current workload, in MiB."""
    import ctypes as c
    class Status(c.Structure):
        _fields_ = [("length", c.c_uint32), ("load", c.c_uint32),
                    ("total", c.c_uint64), ("available", c.c_uint64),
                    ("remaining", c.c_uint64 * 5)]
    status = Status(length=c.sizeof(Status))
    if c.WinDLL("kernel32.dll", winmode=0x800).GlobalMemoryStatusEx(c.byref(status)):
        return status.available >> 20


def show(folder):
    data = summary(folder)
    first = datetime.fromisoformat(data["first"])
    last = datetime.fromisoformat(data["last"])
    print(f"Ошский · {first:%d.%m %H:%M:%S} — {last:%H:%M:%S} · интервалов {data['intervals']}")
    print("ПЧ2 по отсчётам         Интервалов   Дольше 15 с    Макс., с")
    labels = dict(zero="0 Гц", positive="выше 0 Гц", change="смена", unknown="неизвестно")
    for label, key in (("0 Гц", "zero"), ("Выше 0 Гц", "positive"),
                       ("Смена состояния", "change"), ("Нет качества", "unknown")):
        group = data["groups"][key]
        peak = f"{group['max']:.2f}" if group["intervals"] else "—"
        print(f"{label:<23}{group['intervals']:>8}{group['over15']:>14}{peak:>13}")
    repeats = sum(group["same_counter"] for group in data["groups"].values())
    print(f"Повторов счётчика между соседними пробами · {repeats}")
    for gap in sorted(data["gaps"], key=lambda row: -row["duration"])[:5]:
        left, right = (datetime.fromisoformat(gap[k]) for k in ("start", "end"))
        zeros = gap.get("recovery", {}).get("kut", {}).get("single_zero", 0)
        detail = f" · байт 00 × {zeros}" if zeros else ""
        print(f"{left:%H:%M:%S} — {right:%H:%M:%S} · {gap['duration']:.2f} с · "
              f"ПЧ2 {labels[gap['hz']]} · внутри {gap['bench']} отсч. Стенда{detail}")
    stamps = [t for t, _ in read(folder, "Bench") if first <= t <= last]
    spans = [(b-a).total_seconds() for a, b in pairwise(stamps)]
    if spans:
        print(f"Стенд · {stamps[0]:%H:%M:%S} — {stamps[-1]:%H:%M:%S} · "
              f"дольше 15 с {sum(t > 15 for t in spans)} из {len(spans)} · максимум {max(spans):.2f} с")
    else:
        print("Стенд · недостаточно проб для сравнения")
    if "recovery" in data:
        for key, label in (("kut", "Ошский"), ("bench", "Стенд")):
            counts = data["recovery"][key]["counts"]
            print(f"{label} · отдельных нулевых байтов {counts['single_zero']}")
    print("Учтены завершённые интервалы. Пуск внутри паузы точно датировать нельзя.")


if __name__ == "__main__":
    if os.name == "nt":
        try:
            available = free_memory()
            if available is not None:
                print(f"ОЗУ сейчас · доступно {available} МиБ")
        except (OSError, AttributeError):
            print("ОЗУ · показания недоступны")
    try:
        root = Path(os.environ["LOCALAPPDATA"]) / "Oshsky-AfterRAM-29"
        if root.is_symlink() or root.is_junction():
            raise ValueError
        show(root / "Oshsky-Pair-Pump2-29D")
    except (OSError, ValueError, KeyError):
        sys.exit("Недостаточно данных или таблицы недоступны. Monitor оставьте открытым.")

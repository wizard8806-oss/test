"""Compare passive pump, PLC, control station and radio observations on one office PC.

Reads completed rows from the local recorder CSVs, including optional Recovery. No device I/O.
Seconds are wall-clock differences between log entries, not network RTTs.
"""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
import csv
from datetime import datetime, timedelta
from itertools import pairwise
import json
from pathlib import Path
from statistics import median

LIMIT = 15
HEADERS = {
    "Pump2": "Time Mode Reason PV OK Leader RUN Group Source SP Hz2 A2 Tick Version Q2 State Fault Fref Fout Iout PLC SPv SPdrive SPval SPerr SPflags AL AH Map".split(),
    "Bench": ["Time", "PLC"],
    "Link": ["Время ПК", "Событие", "Байт", "CRC"],
    "Recovery": ["Time", "Branch", "Event", "TxMs", "FirstErrMs", "Band"],
    "Service": ["Время ПК", "Чтение Server.log", "SERVICE", "Номер", "Публикация Unix",
                "Измерение Unix", "Код", "CSQ", "RAT", "Питание мВ"],
}


def read(folder, name):
    path = folder / (name + ".csv")
    for item in (folder, path):
        if item.is_symlink() or (hasattr(item, "is_junction") and item.is_junction()):
            raise ValueError("Ссылка вместо папки или файла")
    with path.open("rb") as f:
        length = f.seek(0, 2)
        if length > (65 if name == "Link" else 25) * 1024**2:
            raise ValueError("Слишком большой файл")
        f.seek(0)
        header = HEADERS[name]
        if f.readline(2048).decode("utf-8-sig").strip().split(";") != header:
            raise ValueError("Неизвестные поля " + name)
        last = {}
        while f.tell() < length:
            line = f.readline(min(2048, length - f.tell()))
            if not line.endswith(b"\n"):
                if f.tell() != length:
                    raise ValueError("Слишком длинная строка")
                break
            values = next(csv.reader([line.decode()], delimiter=";"))
            if len(values) != len(header):
                raise ValueError("Неполная строка " + name)
            t = datetime.fromisoformat(values[0])
            # Recovery is appended in per-branch batches, each with its own clock order.
            branch = values[1] if name == "Recovery" else ""
            if t.tzinfo or t < last.get(branch, datetime.min):
                raise ValueError("Проверьте часы " + name)
            last[branch] = t
            yield t, values[1:]


def seconds(a, b):
    return (b - a).total_seconds()


def retry_band(milliseconds):
    return next((str(s) for s in (1, 3, 10) if s * 1000 <= milliseconds < (s + 1) * 1000), "other")


def recovery_summary(rows, first, last, gaps):
    """Time complete observations inside the counter window. Never infer a configured timeout."""
    counts = {name: Counter() for name in ("kut", "bench")}
    timing = {name: [] for name in counts}
    starts = [datetime.fromisoformat(g["start"]) for g in gaps]
    ends = [datetime.fromisoformat(g["end"]) for g in gaps]
    for t, (branch, event, duration, after_error, band) in rows:
        if branch not in counts:
            raise ValueError("Неизвестная ветвь Recovery")
        start = t
        measurement = None
        if event == "next_tx":
            total, tail = int(duration), int(after_error)
            if not 0 <= tail <= total or band != retry_band(total):
                raise ValueError("Несогласованные интервалы Recovery")
            start = t - timedelta(milliseconds=total)
            measurement = total, total - tail, tail
            event = "tx_" + band
        elif event not in ("single_zero", "single_nonzero", "single_unknown") or any((duration, after_error, band)):
            raise ValueError("Неизвестное событие Recovery")
        if not first < start <= t < last:
            counts[branch]["outside_window"] += 1
            continue
        counts[branch][event] += 1
        if measurement:
            timing[branch].append(measurement)
        i = bisect_left(starts, start) - 1
        if i >= 0 and t < ends[i]:
            gaps[i].setdefault("recovery", {}).setdefault(branch, Counter())[event] += 1

    result = {}
    for name, samples in timing.items():
        result[name] = {"counts": counts[name], "measured": len(samples)}
        if samples:
            for label, values in zip(("tx_to_tx_ms", "tx_to_err_ms", "err_to_tx_ms"), zip(*samples), strict=True):
                result[name][label] = dict(min=min(values), median=median(values), max=max(values))
    return result


def summary(folder):
    clock, drives = [], {}
    for t, row in read(folder, "Pump2"):
        data = dict(zip(HEADERS["Pump2"][1:], row, strict=True))
        if data["PLC"]:
            clock.append((t, int(data["PLC"])))
        if data["Q2"] or data["Hz2"]:
            q, hz = data["Q2"], int(data["Hz2"] or -1)
            drives[t] = ("unknown" if data["Version"] != "27401" else
                         "positive" if q == "2" and 0 < hz <= 5990 else
                         "zero" if q == "1" and hz == 0 else "unknown")
    bench = [t for t, _ in read(folder, "Bench")]
    service = list(read(folder, "Service"))
    result = compare(clock, drives, bench, service, read(folder, "Link"))
    if (folder / "Recovery.csv").exists():
        result["recovery"] = recovery_summary(read(folder, "Recovery"), clock[0][0], clock[-1][0], result["gaps"])
    return result


def compare(clock, drives, bench, service, links):
    """Only group by observed states, never impute an unchanged speed inside a gap."""
    dt = sorted(drives)
    st = [t for t, _ in service]
    if any(x >= y for x, y in pairwise(t for t, _ in clock)):
        raise ValueError("Неоднозначное время чтения счётчика")
    if len(clock) < 2:
        raise ValueError("Недостаточно подтверждённых чтений счётчика")
    groups = {key: Counter() for key in ("zero", "positive", "change", "unknown")}
    gaps = []
    stream = iter(links)
    event = next(stream, None)
    first_link = event[0] if event else None

    def at(t):
        pos = bisect_right(dt, t) - 1
        return drives[dt[pos]] if pos >= 0 and seconds(dt[pos], t) <= LIMIT else "unknown"

    for (a, x), (b, y) in pairwise(clock):
        span = seconds(a, b)
        states = {at(a), at(b)}
        states.update(drives[t] for t in dt[bisect_right(dt, a):bisect_left(dt, b)])
        key = "unknown" if "unknown" in states else "change" if len(states) > 1 else at(a)
        g = groups[key]
        g["intervals"] += 1
        g["seconds"] += span
        g["over15"] += int(span > LIMIT)
        g["max"] = max(g["max"], span)
        g["beyond15"] += max(span - LIMIT, 0)
        g["same_counter"] += x == y
        n = Counter()
        last_tx = None
        error = False
        while event and event[0] < b:
            t, (kind, size, crc) = event
            event = next(stream, None)
            if t <= a:
                continue
            if kind == "Tx":
                if last_tx and error and crc == "OK" and size == "8":
                    delay_ms = round(seconds(last_tx, t) * 1000)
                    suffix = retry_band(delay_ms)
                    band = "tx_other" if suffix == "other" else "tx" + suffix
                    n[band] += 1
                    n[band + "_ms"] += delay_ms
                last_tx = t if crc == "OK" and size == "8" else None
                error = False
                n["tx"] += 1
            elif kind == "ERR":
                error = True
                n["error_lines"] += 1
            elif kind == "Rx":
                n["rx"] += 1
                n["rx_ok"] += crc == "OK"
                n["single"] += size == "1"
                if crc == "OK":
                    last_tx, error = None, False
        covered = bool(first_link and first_link <= a and event is not None)
        if covered:
            g["link_intervals"] += 1
            g.update(n)
        if span <= LIMIT:
            continue
        controls = bench[bisect_right(bench, a):bisect_left(bench, b)]
        observed = service[bisect_right(st, a):bisect_left(st, b)]
        radio = {int(r[4]): (int(r[6]), int(r[8])) for t, r in observed
                 if r[1] == "OK" and a.timestamp()+1 < int(r[4]) <= int(r[3]) < b.timestamp()-1
                 and t.timestamp()-15 <= int(r[4]) <= int(r[3]) <= t.timestamp()}
        power = [v for _, v in radio.values() if v > 0]
        signals = [v for v, _ in radio.values() if 0 <= v <= 32]
        times = [a, *(t for t, _ in observed), b]
        loss = any(seconds(s, e) > 5 for s, e in pairwise(times))
        invalid = sum(r[0] in ("EMPTY", "UNREADABLE") for _, r in observed)
        gaps.append(dict(start=a.isoformat(" ", timespec="milliseconds"),
                         end=b.isoformat(" ", timespec="milliseconds"),
                         duration=span, step=(y - x) % 65536, hz=key,
                         link=n if covered else None, bench=len(controls), radio=len(radio),
                         mv=[min(power), max(power)] if power else None,
                         csq=[min(signals), max(signals)] if signals else None,
                         bad_log=bool(loss or invalid)))
    for g in groups.values():
        for stat in ("seconds", "beyond15"):
            g[stat] = round(g[stat], 3)
    return dict(first=clock[0][0].isoformat(" "), last=clock[-1][0].isoformat(" "),
                intervals=len(clock)-1, groups=groups, gaps=gaps)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Сравнение интервалов опроса при работе ПЧ2")
    parser.add_argument("folder", type=Path)
    print(json.dumps(summary(parser.parse_args().folder), ensure_ascii=False, indent=2))

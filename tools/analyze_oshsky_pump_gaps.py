"""Read the existing station, link and service CSV files on the recording PC.

Compare gaps between drive blocks with gaps between PLC clock readings.
An interval is grouped by the last fresh Hz observation before it. RUN may
already be set when the drive is waiting for pressure to fall.
"""

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
from itertools import pairwise
import json
from pathlib import Path

from compare_oshsky_nights import confirmed_frequencies, rows, seconds, service_evidence


def ordered(records):
    data = list(records)
    if any(a > b for (a, _), (b, _) in pairwise(data)):
        raise ValueError("Обратный ход времени в записи")
    return data


def clock(t):
    return t.isoformat(" ", timespec="milliseconds")


def link_timing(events, a, b):
    """Describe adjacent MasterOPC log entries, without inferring frame pairs."""
    def entry(event):
        stamp, row = event
        return dict(time=clock(stamp), event=row[1], size=int(row[2]) if row[2] else None, crc=row[3] or None)

    def around(index):
        # The boundary Rx can provide context but is not an interior event.
        return [entry(e) for e in events[max(0, index - 1):index + 2]]

    summary = {}
    if len(events) > 1:
        start, end = max(pairwise(events), key=lambda pair: pair[1][0] - pair[0][0])
        summary["longest_step"] = dict(
            seconds=seconds(start[0], end[0]), start=entry(start), end=entry(end)
        )
    for i, (t, row) in enumerate(events):
        if a < t < b:
            if row[1] == "ERR" and "first_error" not in summary:
                summary["first_error"] = around(i)
            if row[1:3] == ["Rx", "1"] and "first_single_byte" not in summary:
                summary["first_single_byte"] = around(i)
    return summary


def analyze(station, links, service, pump=2):
    if pump not in range(1, 5):
        raise ValueError("Нужен номер насоса от 1 до 4")
    station, links, service = map(ordered, (station, links, service))
    link_times = [t for t, _ in links]
    service_times = [t for t, _ in service]
    drives, ticks, pressures = [], [], []
    for t, r in station:
        if r[1] == "Приводы":
            drives.append((t, confirmed_frequencies(r)[pump - 1]))
        elif r[1] == "Связь":
            ticks.append((t, int(r[15])))
        elif r[1] == "Станция":
            pv = float(r[2].replace(",", ".")) if r[2] and r[14] == "1" else None
            pressures.append((t, pv if pv is not None and 0 <= pv <= 16 else None))
    drive_times = [t for t, _ in drives]
    pressure_times = [t for t, _ in pressures]

    def recent(points, times, at):
        i = bisect_right(times, at) - 1
        if i >= 0 and seconds(times[i], at) <= 10:
            return points[i][1]
        return None

    def evidence(a, b):
        # Boundary replies belong to the measurements on the edges.
        packets = links[bisect_right(link_times, a) : bisect_left(link_times, b)]
        probes = service[bisect_right(service_times, a) : bisect_left(service_times, b) + 1]
        status, counts = service_evidence(probes, packets, a, b)
        covered = bool(link_times) and link_times[0] <= a and b <= link_times[-1]
        return dict(
            start=clock(a),
            end=clock(b),
            seconds=seconds(a, b),
            link_spans_edges=covered,
            link_timing=link_timing(links[bisect_left(link_times, a) : bisect_right(link_times, b)], a, b),
            pv_before=recent(pressures, pressure_times, a),
            tx=counts["Tx"],
            rx=counts["Rx"],
            errors=counts["ERR"],
            single_bytes=sum(r[1:3] == ["Rx", "1"] for _, r in packets),
            invalid=counts["invalid"],
            service=sorted(status),
        )

    def intervals(points, is_drive):
        groups = {key: Counter() for key in ("positive", "zero", "unknown")}
        gaps = []
        for (a, left), (b, right) in pairwise(points):
            hz = recent(drives, drive_times, a)
            group = groups["unknown" if hz is None else "positive" if hz > 0 else "zero"]
            group["intervals"] += 1
            if seconds(a, b) > 15:
                group["over_15s"] += 1
                gap = evidence(a, b)
                gap.update(hz_before=hz)
                if is_drive:
                    gap.update(hz_after=right)
                else:
                    gap.update(clock_step=(right - left) % 65536)
                gaps.append(gap)
        return dict(samples=len(points), groups=groups, gaps=gaps)

    positive = [(t, hz) for t, hz in drives if hz is not None and hz > 0]
    return dict(
        pump=pump,
        first=clock(station[0][0]) if station else None,
        last=clock(station[-1][0]) if station else None,
        positive=len(positive),
        unknown=sum(v is None for _, v in drives),
        first_positive=[clock(positive[0][0]), positive[0][1]] if positive else None,
        last_positive=[clock(positive[-1][0]), positive[-1][1]] if positive else None,
        drives=intervals(drives, True),
        counter=intervals(ticks, False),
    )


def read_recording(folder, pump):
    if folder.is_symlink() or (hasattr(folder, "is_junction") and folder.is_junction()):
        raise ValueError("Ссылка вместо папки записи")
    return analyze(
        rows(folder, "Station.csv", (23,)),
        rows(folder, "Link.csv", (4,)),
        rows(folder, "Service.csv", (10,)),
        pump,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Паузы опроса при работе ПЧ")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--pump", type=int, default=2, choices=range(1, 5))
    args = parser.parse_args()
    print(json.dumps(read_recording(args.folder, args.pump), ensure_ascii=False, indent=2))

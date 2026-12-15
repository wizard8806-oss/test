"""Offline capacity check for the Oshsky 15 Dec capture, in integer ms.

This consumes the public CSVs only. M1/M2 are logical offsets, never PLC
destinations. No profile, network, live tag access or command generation.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
import csv
from datetime import datetime
from pathlib import Path

from analyze_oshsky_gateway_gaps import analyze, events
from oshsky_modbus_readonly import (
    COUNTERS, FRESHNESS_SECONDS, MAX_GAP, MAX_REGISTERS, WRITERS, supported_source,
)

ASSETS = Path(__file__).resolve().parents[1] / "docs/reports/assets/oshsky-antenna-50684ff"
LIMIT = FRESHNESS_SECONDS * 1000
# Each tuple is (existing PDU, source words). Six original spans include
# every RW. The two hypothetical RO mirrors end with different heartbeats.
BLOCKS = {
    "R2100": [(2100, 26)],
    "R2500": [(2500, 14)],
    "R2800": [(2800, 26)],
    "R3610": [(3610, 18)],
    "R3640": [(3640, 10)],
    "R3780": [(3780, 20)],
    "M1": [(2300, 9), (2329, 1), (2360, 1), (2550, 5), (2850, 7),
           (2669, 1), (2884, 2), (2840, 1)],
    "M2": [(720, 4), (2180, 4), (2200, 8), (2132, 2), (2140, 1),
           (2150, 2), (3120, 6)],
}


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def layout(bindings):
    """Map complete source items once, with no implicit packing of holes."""
    slots = {}
    for block, runs in BLOCKS.items():
        index = 0
        for start, words in runs:
            for address in range(start, start + words):
                if address in slots or index >= MAX_REGISTERS:
                    raise ValueError("Overlapping sources or oversized block")
                slots[address] = (block, index)
                index += 1

    result = []
    seen, identifiers, occupied = set(), set(), set()
    for row in sorted(bindings, key=lambda t: int(t["pdu"])):
        item = row["item"]
        name = item.removeprefix("codex.Device1.")
        ident = int(row["variable_id"])
        pdu, words = int(row["pdu"]), int(row["words"])
        if not name or name == item or name in seen or ident in identifiers:
            raise ValueError(f"Unknown or duplicate item: {item}")
        if (not supported_source(name, pdu, row["device_type"])
                or words != (2 if name in COUNTERS else 1)):
            raise ValueError(f"Wrong source type or width: {item}")
        if pdu not in slots:
            raise ValueError(f"No slot for {item}")
        block, offset = slots[pdu]
        if (row["permission"] != ("ReadWrite" if name in WRITERS else "ReadOnly")
                or name in WRITERS and (WRITERS[name] != pdu or block.startswith("M"))):
            raise ValueError(f"Unexpected access or relocated writer: {item}")
        for i in range(words):
            if pdu + i in occupied or slots.get(pdu + i) != (block, offset + i):
                raise ValueError(f"Overlapping or split item: {item}")
            occupied.add(pdu + i)
        seen.add(name)
        identifiers.add(ident)
        result.append(dict(item=item, variable_id=ident, source_pdu=pdu, words=words,
                           original_access=row["permission"], logical_block=block,
                           offset_words=offset))
    if len(seen) != 117 or not (set(WRITERS) | set(COUNTERS)) <= seen:
        raise ValueError("Incomplete source map")
    return result


def coverage(items):
    """Maximum distinct complete items that k bounded FC03 reads can cover.

    Items arrive sorted by address, nonoverlapping. At each suffix, skip
    the first item or read a valid prefix then spend one fewer read on the
    rest. Overlapping reads cannot improve this optimum.
    """
    count = len(items)
    best = [0] * (count + 1)
    maxima = [0]
    while best[0] < count:
        previous, best = best, [0] * (count + 1)
        for i in reversed(range(count)):
            start = items[i]["source_pdu"]
            end = start
            best[i] = best[i + 1]
            for j in range(i, count):
                address = items[j]["source_pdu"]
                if address - end > MAX_GAP or address + items[j]["words"] - start > MAX_REGISTERS:
                    break
                end = address + items[j]["words"]
                best[i] = max(best[i], j - i + 1 + previous[j + 1])
        if best[0] <= maxima[-1]:
            raise ValueError("Uncoverable item")
        maxima.append(best[0])
    return maxima


def span_rows(window, stream):
    """Use only consecutive RX events within a segment, across all phases.

    For N cyclic reads and a batch of K, the first item in the batch may
    remain visible from its reply until N+K-1 replies later. There is no
    DA, UI or copy latency in this model.
    """
    result = analyze(stream, include_cadence=True)
    spans = result["cadence"]["sliding_rx_spans"]
    n = len(BLOCKS)
    for step in sorted({5, 6, n, n + 1, n + 2, 2 * n - 1, 17, 18}):
        span = spans[step - 1]
        if not span["n"]:
            continue
        yield dict(window=window, steps=step, intervals=span["n"],
                   worst_from_ms=span["max_start_ms"], worst_to_ms=span["max_end_ms"],
                   max_ms=span["max_ms"], margin_ms=LIMIT - span["max_ms"],
                   ge_15s=span["ge_15000_ms"])


def batch_phases(stream):
    """Try every alignment of full batches on the continuous control trace."""
    replies = []
    previous = None
    for event in events(stream):
        if event.kind == "break" or previous == event.kind:
            raise ValueError("Phase comparison requires uninterrupted alternating traffic")
        previous = event.kind
        if event.kind == "rx":
            replies.append(event.ms)
    for size in range(5, len(BLOCKS) + 1):
        for offset in range(size):
            # The first RX is at i. The last RX of the next batch is at
            # i + 2*size - 1. Exclude partial batches at both boundaries.
            starts = replies[offset::size]
            ends = replies[offset + 2 * size - 1::size]
            ages = [b - a for a, b in zip(starts, ends)]
            if not ages:
                raise ValueError("Not enough replies for a full phase comparison")
            worst = ages.index(max(ages))
            yield dict(batch_size=size, first_rx_index=offset, complete_pairs=len(ages),
                       worst_from_ms=starts[worst], worst_to_ms=ends[worst],
                       max_age_ms=ages[worst], ge_15s=sum(a >= LIMIT for a in ages))


def ms(clock):
    t = datetime.strptime(clock, "%H:%M:%S.%f")
    return ((t.hour * 60 + t.minute) * 60 + t.second) * 1000 + t.microsecond // 1000


def recovery(items, sources, reads, markers):
    """Reconstruct the 31 DA samples, not Client ticks or equipment state."""
    if (len(sources) != len(items) or {s["item"] for s in sources} != {i["item"] for i in items}
            or any(s["quality"] != "192" for s in sources)):
        raise ValueError("Incomplete or non-GOOD source series")
    # Elapsed since an observed value change is distinct from DA source age.
    moves = sorted(ms(row["to_msk"]) for row in markers if row["marker"] == "PlcAliveCounter")
    fields = ["source_msk_20", "source_msk_21", "source_msk_43", "source_msk_50"]
    stamps = {}
    previous = -1
    for sample in reads:
        clock = sample["after_msk"]
        now = ms(clock)
        if not previous < ms(sample["before_msk"]) <= now or int(sample["good"]) != len(items):
            raise ValueError(f"Unexpected read boundary or quality at {clock}")
        previous = now
        changed = sample["changed_stamps"]
        if not stamps or changed != "0":
            if changed != (str(len(items)) if stamps else "") or not fields:
                raise ValueError(f"Partial or unknown timestamp series at {clock}")
            field = fields.pop(0)
            new = {s["item"].split(".")[-1]: ms(s[field]) for s in sources}
            if any(not stamps.get(k, -1) < stamp <= now for k, stamp in new.items()):
                raise ValueError(f"Non-advancing or future timestamp at {clock}")
            stamps = new
        age = {key: now - stamp for key, stamp in stamps.items()}
        old = sum(value > LIMIT for value in age.values())
        if int(sample["older_15s"]) != old:
            raise ValueError(f"Stale item count mismatch at {clock}")
        index = bisect_right(moves, now)
        elapsed = now - moves[index - 1] if index else None
        yield dict(observed_msk=clock, over_15s=old, oldest_ms=max(age.values()),
                   since_observed_move_ms=elapsed, counter_stamp_ms=age["PlcAliveCounter"],
                   mode_ms=age["StationMode"],
                   run_mask_ms=age["PumpRunOutputMask"], pressure_ms=age["PressurePV_x100"],
                   setpoint_command_ms=age["PressureSP_Command"],
                   setpoint_mirror_ms=age["PressureSP_x100"], current_ms=age["CurrentExportHeartbeat"])
    if fields:
        raise ValueError("Missing timestamp series")


def reports():
    replay = ASSETS / "replay"
    items = layout(read(replay / "bindings.csv"))
    maxima = coverage(items)
    spans = []
    for window in ("A", "B", "history", "control"):
        with (ASSETS / "intervals" / f"{window}.csv").open(encoding="utf-8-sig", newline="") as stream:
            spans.extend(span_rows(window, stream))
    with (ASSETS / "intervals/control.csv").open(encoding="utf-8-sig", newline="") as stream:
        phases = list(batch_phases(stream))
    return {
        "coverage": [dict(replies=i, max_complete_tags=value, at_least_missing=len(items) - value)
                     for i, value in enumerate(maxima)],
        "recovery": list(recovery(items, read(replay / "sources.csv"), read(replay / "reads.csv"),
                                  read(ASSETS / "intervals/markers.csv"))),
        "layout": items, "spans": spans, "phases": phases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New directory for the CSVs")
    args = parser.parse_args()
    tables = reports()
    args.out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (args.out / f"{name}.csv").open("x", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        print(f"{name}: {len(rows)}")


if __name__ == "__main__":
    main()

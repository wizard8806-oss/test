"""Offline station design helper. No device, database or SCADA access."""
import argparse
import csv
from datetime import datetime, timedelta
import hashlib
import io
import json
from pathlib import Path
import re
import statistics

from audit_oshsky_r1m import BINDINGS, BINDINGS_SHA

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui/station-comparison"
HISTORY = ROOT / "docs/reports/assets/oshsky-antenna-50684ff/intervals"
WINDOW = 900_000
BUCKET = 15_000
FORMAT = "station-observation-draft-1"
WRITE_WORDS = {2100, 3640, 3641, 3792, 3793}


def kits(path):
    """Public aliases only. A kit must have distinct routes and its own identity."""
    rows = json.loads(path.read_text(encoding="utf-8-sig"))
    fields = {"kit", "id", "type", "modem", "main", "service", "prefix"}
    if not isinstance(rows, list) or not 2 <= len(rows) <= 16:
        raise ValueError("Expected 2–16 kits")
    used = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != fields or not all(
                isinstance(v, str) for v in row.values()):
            raise ValueError("Only declared aliases belong in the kit list")
        if (not re.fullmatch(r"[0-9]{2}", row["kit"]) or row["type"] not in ("site", "bench")
                or not re.fullmatch(r"[a-z][a-z0-9-]{1,47}", row["id"])
                or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*\.", row["prefix"])
                or not all(re.fullmatch(r"[a-zA-Z][\w-]{1,47}", row[k], re.ASCII)
                           for k in ("modem", "main", "service"))):
            raise ValueError("Invalid kit, station ID, prefix or local alias")
        for key in fields - {"type"}:
            entry = ("route" if key in ("main", "service") else key, row[key].casefold())
            if entry in used:
                raise ValueError("Already in use: " + key)
            used.add(entry)
    if [(r["id"], r["type"]) for r in rows[:2]] != [("station-001", "site"), ("bench-01", "bench")]:
        raise ValueError("Keep the original field and bench identities for the preview")
    return rows


def reference(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def template():
    raw = BINDINGS.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != BINDINGS_SHA:
        raise ValueError("Unreviewed source mapping")
    data = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    if (len(data) != 117 or len({r["item"] for r in data}) != 117
            or {int(r["pdu"]) for r in data if r["permission"] != "ReadOnly"} != WRITE_WORDS
            or not all(r["item"].startswith("codex.Device1.") for r in data)):
        raise ValueError("Reference contract changed")
    return [dict(name=r["item"].removeprefix("codex.Device1."), pdu=int(r["pdu"]),
                 words=int(r["words"]), deviceType=r["device_type"], access="ReadOnly")
            for r in data]


def plan(request, inventory):
    """Translate only kit and display name. Never accept binding or rights overrides."""
    if (not isinstance(request, dict) or set(request) != {"format", "inventory", "stations"}
            or request["format"] != FORMAT or request["inventory"] != reference(inventory)
            or not isinstance(request["stations"], list) or not request["stations"]):
        raise ValueError("Invalid draft or different inventory")
    by_code = {k["kit"]: k for k in inventory}
    names = set()
    stations = []
    tags = template()
    for item in request["stations"]:
        if (not isinstance(item, dict) or set(item) != {"kit", "name"}
                or not isinstance(item["kit"], str) or item["kit"] not in by_code):
            raise ValueError("Unknown or duplicate kit")
        name = item["name"]
        if (not isinstance(name, str) or not 1 <= len(name) <= 42
                or " ".join(name.split()) != name or not name.isprintable()
                or name.casefold() in names):
            raise ValueError("Invalid or duplicate station name")
        names.add(name.casefold())
        kit = by_code.pop(item["kit"])
        namespace = kit["id"]
        bindings = [dict(t, item=kit["prefix"] + t["name"]) for t in tags]
        stations.append(dict(**kit, name=name, enabled=False, commandEnabled=False,
                             staleSeconds=15, expectedMap=32, pumpSlots=4,
                             radioFile=f"{namespace}/radio.txt", archiveKey=namespace,
                             bindings=bindings))
    if stations[0]["id"] != "station-001":
        raise ValueError("First station missing or reassigned")
    return dict(format="observation-review-1", purpose="offline-review-only",
                sourceSHA256=BINDINGS_SHA, stations=stations)


def read_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def summarize(folder, start):
    """Use known complete intervals only. A gap in observations remains a gap."""
    fmt = "%H:%M:%S.%f"
    def offset(value):
        dt = datetime.strptime(value, fmt) - datetime.strptime(start, fmt)
        return round(dt.total_seconds() * 1000) % 86_400_000

    series = {name: [None] * (WINDOW // BUCKET) for name in ("plc", "reply", "wait", "signal")}
    def add(key, ms, value):
        if not 0 <= ms < WINDOW or value < 0:
            raise ValueError("Outside 15 minute window")
        idx = ms // BUCKET
        old = series[key][idx]
        if old is None or key == "signal" or value > old:
            series[key][idx] = value

    gaps, replies, waits, signals, delayed = [], [], [], [], []
    last_end = -1
    for row in read_rows(folder / "markers.csv"):
        if row["marker"] != "PlcAliveCounter":
            continue
        end, duration = offset(row["to_msk"]), int(row["interval_ms"])
        begin = offset(row["from_msk"])
        if begin < last_end or duration <= 0 or abs(end - begin - duration) > 1:
            raise ValueError("Overlapping or inconsistent marker intervals")
        last_end = end
        add("plc", end, duration)
        gaps.append(duration)
        if duration >= 15_000:
            delayed.append([begin + 15_000, end])
    prev = None
    for row in read_rows(folder / "control.csv"):
        now, event = int(row["ms"]), row["event"]
        if not 0 <= now < WINDOW or (prev and now < prev[0]):
            raise ValueError("Out of order Gateway events")
        if event not in {"tx", "rx", "break"}:
            raise ValueError("Unexpected Gateway event")
        if prev and (prev[1], event) in (("tx", "rx"), ("rx", "tx")):
            key = "reply" if event == "rx" else "wait"
            duration = now - prev[0]
            add(key, now, duration)
            (replies if key == "reply" else waits).append(duration)
        prev = (now, event)
    last = -1
    for row in read_rows(folder / "service.csv"):
        ms, csq = int(row["measured_ms"]), int(row["csq"])
        if not last < ms < WINDOW or (not 0 <= csq <= 32 and csq != 99):
            raise ValueError("Unexpected Service sample")
        last = ms
        if csq != 99:
            add("signal", ms, csq)
            signals.append(csq)
        else:
            series["signal"][ms // BUCKET] = None
    def stats(values):
        if not values:
            return None
        return dict(n=len(values), median=statistics.median(values),
                    p95=sorted(values)[(95 * len(values) - 1) // 100], maximum=max(values))
    return dict(series=series, plc=stats(gaps), reply=stats(replies), wait=stats(waits),
                signal=[min(signals), max(signals)] if signals else None,
                delays=len(delayed) if gaps else None, delayed=delayed)


def compare(folders, inventory):
    """Pack two aligned exports, keeping local route aliases and raw events private."""
    by_code = {r["kit"]: r for r in inventory}
    entries, seen = [], set()
    for folder in folders:
        source = json.loads((folder / "window.json").read_text(encoding="utf-8-sig"))
        fields = {"kit", "modem", "main", "service", "startMsk", "seconds"}
        if not isinstance(source, dict) or set(source) != fields or source["seconds"] != 900:
            raise ValueError("Expected a 900 s station export")
        if not isinstance(source["startMsk"], str) or not isinstance(source["kit"], str):
            raise ValueError("Expected a timestamp and a kit number")
        stamp = datetime.fromisoformat(source["startMsk"])
        if stamp.utcoffset() != timedelta(hours=3) or stamp.microsecond % 1000:
            raise ValueError("Expected Moscow time with millisecond resolution")
        start = stamp.isoformat(timespec="milliseconds")
        kit = by_code.pop(source["kit"], None)
        if not kit or any(source[k] != kit[k] for k in ("modem", "main", "service")):
            raise ValueError("Unrecognized or reused kit or incorrect channel assignments")
        if entries and entries[0]["startMsk"] != start:
            raise ValueError("Windows must start at the same time")
        # Ignore filenames, unused columns, BOM and CRLF when checking for copied data.
        for name, columns in (("control", ("ms", "event")), ("service", ("measured_ms", "csq")),
                              ("markers", ("from_msk", "to_msk", "interval_ms"))):
            rows = read_rows(folder / (name + ".csv"))
            signal = [[row[c] for c in columns] for row in rows
                      if name != "markers" or row["marker"] == "PlcAliveCounter"]
            if signal:
                digest = (name, reference(signal))
                if digest in seen:
                    raise ValueError("Identical source data, verify independent routes: " + name)
                seen.add(digest)
        data = summarize(folder, stamp.strftime("%H:%M:%S.%f"))
        if not any(data[key] for key in ("plc", "reply", "wait", "signal")):
            raise ValueError("No observations for this station")
        entries.append(dict(kit=kit["kit"], startMsk=start, seconds=900, data=data))
    return dict(format="station-pair-1", inventory=reference(inventory), entries=entries)


def render_html(page, css, script):
    html = (UI / page).read_text(encoding="utf-8")
    common = (ROOT / "ui/operator-console/styles.css").read_text(encoding="utf-8")
    palette = re.search(r"(?m)^:root\{[^}]+\}", common).group()
    return (html.replace("/*PALETTE*/", palette)
            .replace("/*CSS*/", (UI / css).read_text(encoding="utf-8"))
            .replace("/*APP*/", (UI / script).read_text(encoding="utf-8")))


def build(inventory):
    data = dict(kits=inventory, inventory=reference(inventory), format=FORMAT,
                history=summarize(HISTORY, "16:24:10.166"))
    html = render_html("index.template.html", "styles.css", "app.js")
    return html.replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("<", r"\u003c"))


def phone():
    """Self-contained exercises, deliberately independent of the operator's inventory."""
    return render_html("phone.template.html", "phone.css", "phone.js")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kits", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--phone", action="store_true", help="Build the mobile demo using only synthetic data")
    action.add_argument("--draft", type=Path, help="Turn a downloaded draft into a review plan")
    action.add_argument("--pair", type=Path, nargs=2, help="Pack two simultaneous export directories")
    parser.add_argument("output", type=Path, help="New HTML or review JSON, never an installed project")
    args = parser.parse_args()
    if args.phone and args.kits:
        parser.error("The phone demo does not accept a station inventory")
    if args.phone:
        text, suffix = phone(), ".html"
    else:
        inv = kits(args.kits or UI / "kits.json")
        if args.draft or args.pair:
            result = (compare(args.pair, inv) if args.pair else
                      plan(json.loads(args.draft.read_text(encoding="utf-8-sig")), inv))
            text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
            suffix = ".json"
        else:
            text, suffix = build(inv), ".html"
    if args.output.suffix.lower() != suffix:
        parser.error("Expected a new " + suffix + " file")
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(text)


if __name__ == "__main__":
    main()

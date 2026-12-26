"""Offline r1q and Samkoon diagnostic extension. No control changes or live connections."""
import argparse
import hashlib
from pathlib import Path
import re

from audit_oshsky_r1m import aligned_mentions, checked, dependencies, indexed, opc_words
from audit_oshsky_remote_writers import bus_audit
from build_cascade_r10 import bit, cmp, mov, r
from build_oshsky_cascade_r3 import assemble, network_inventory, u16
from build_oshsky_selective_hmi import macro_mirrors, qs, record
from build_oshsky_sound_transfer import address
from prepare_oshsky_home_manual import HOME
from prepare_oshsky_manual_reasons import LABELS, local_status_edit
from prepare_oshsky_r1q import CANDIDATE
from prepare_telemetry_hmi_r19 import replace_records
from skm_alarm_catalog import validate_alarm_catalog
from skm_project_header import read_project_header
from verify_oshsky_reset_hmi_words import verify as transfers

PANEL = "76e1897c279243e690d664d47f27e39cf2d3ded12461e52217904707120e5abc"
FIELDS = {f"R{n}" for n in range(2384, 2389)}
TAG = 27631  # Local format of the read-only notice group, not a command.
ANCHOR = "95.R018 | RECOVERY_INPUT_ALLOWED#1"
DETAILS = (
    (1, "Задание Гц отклонено"), (2, "Ошибка записи Гц"),
    (3, "Ошибка чтения Гц"), (4, "Гц не совпадают"),
    (5, "Тайм-аут задания Гц"), (6, "Передача Гц отменена"),
    (90, "Сбой передачи Гц"), (100, "Сбой режима ПЧ"),
)
TEXT = tuple(t for _, t in DETAILS) + ("RUN, Гц не подтверждены",)
HELPER = Path(__file__).resolve().parents[1] / "assets/hmi/oshsky-cascade-r3/oshsky_frequency_notice.c"


def notice_plan():
    # M1644..47 are existing transfer-needed flags. The last statement has
    # priority over a pending indication if a fault just occurred this scan.
    rows = []
    for i in range(4):
        out = r(2384+i)
        rows.extend([
            (f"CLEAR_{i+1}", bit("ORG", 2008) + mov(out, 0)),
            (f"PENDING_{i+1}", bit("ORG", 1644+i) + mov(out, 7)),
            (f"DETAIL_{i+1}", cmp("ORG", "=", r(2380+i), 8) + mov(out, r(2390+i), False)),
        ])
    rows.append(("VERSION", bit("ORG", 2008) + mov(r(2388), TAG)))
    return [(f"95.SMW{j:03} | MAN_NOTICE_{name}", body) for j, (name, body) in enumerate(rows, 1)]


def build_plc(raw):
    if hashlib.sha256(raw).hexdigest() != CANDIDATE:
        raise ValueError("Expected r1q")
    part, old = indexed(raw)
    bus = bus_audit(old, part["records"], include_sources=True)
    reads, writes = dependencies(old, bus)
    if (FIELDS.intersection(reads) or FIELDS.intersection(writes)
            or FIELDS.intersection(opc_words()) or aligned_mentions(old, set(), FIELDS)
            or any(w.encode() in raw for w in FIELDS)):
        raise ValueError("Diagnostic words are in use")
    plan = notice_plan()
    out, _, _, _ = assemble(raw, *network_inventory(raw), {}, {ANCHOR: plan})
    new_part, new = indexed(out)
    pos = list(old).index(ANCHOR)
    expected = list(old.items())
    expected[pos:pos] = [(label.split(" | ")[0], body) for label, body in plan]
    if list(new.items()) != expected or u16(new_part["image"], 264) <= 0:
        raise ValueError("Changed original PLC logic or exceeded capacity")
    new_bus = bus_audit(new, new_part["records"], include_sources=True)
    now_reads, now_writes = dependencies(new, new_bus)
    if (bus != new_bus or FIELDS.intersection(now_reads)
            or {k: v for k, v in now_writes.items() if k not in FIELDS} != writes
            or set(now_writes) - set(writes) != FIELDS):
        raise ValueError("Unexpected I/O, writers or readers")
    return out


def batch_changes(raw, words=9):
    # Extend the existing read, keeping the first four words intact.
    alias = "OshManState"
    kind = "Batch 16-Bit Unsigned Int"
    def native(size):
        return qs(alias) + qs(kind) + qs(str(size)) + qs("R") + address("R", 2380)
    old = native(8)
    start = raw.index("AlarmWords#".encode("utf-16-be")) - 4
    packed = raw[start:start+4+int.from_bytes(raw[start:start+4], "big")]
    s = packed[4:].decode("utf-16-be")
    marker = f"{alias}#{kind}#8#R#R#2380#"
    if raw.count(old) != 1 or s.count(marker) != 1:
        raise ValueError("Unexpected batch layout")
    return [(raw.index(old), old, native(2*words)),
            (start, packed, qs(s.replace(marker, marker.replace("#8#", f"#{2*words}#"))))]


def build_panel(raw, *, tag=TAG, words=9, helper=HELPER, warnings=TEXT):
    if hashlib.sha256(raw).hexdigest() != PANEL:
        raise ValueError("Expected saved Manual Status project")
    if any(w.encode("utf-16-be") in raw for w in FIELDS):
        raise ValueError("Notice fields already used")
    pos = raw.index("AlarmWords#".encode("utf-16-be")) - 4
    end = pos + 4 + int.from_bytes(raw[pos:pos+4], "big")
    data = raw[pos+4:end].decode("utf-16-be")
    batches = re.findall(r"#Batch 16-Bit Unsigned Int#(\d+)#R#R#(\d+)#", data)
    if len(batches) != 14:
        raise ValueError("Unexpected number of read groups")
    for size, start in batches:
        if int(start) < 2380+words and int(start) + int(size)//2 > 2384:
            raise ValueError("Overlapping read group")
    old, mirror = macro_mirrors(raw)
    code = old[4:].decode("utf-16-be")
    call, entry = "    OshHomeManual(p);", "void Macro_main(IN *p)"
    if old != mirror or raw.count(old) != 2 or code.count(entry) != 1 or code.count(call) != 1:
        raise ValueError("Unexpected macro")
    src = (f"#define NOTICE_TAG {tag}u\n#define NOTICE_HOME {len(HOME)}u\n"
           f"#define NOTICE_MANUAL {len(LABELS)}u\n" + helper.read_text(encoding="utf-8"))
    code = code.replace(entry, src.replace("\n", "\r\n") + "\r\n" + entry)
    macro = qs(code.replace(call, call+"\r\n    OshFrequencyNotice(p);"))
    edits = [(m.start(), old, macro) for m in re.finditer(re.escape(old), raw)]
    edits += batch_changes(raw, words)
    for page, start, step, word, labels in ((1, 40056, 33, 54604, HOME), (7, 9012, 28, 54600, LABELS)):
        for i in range(4):
            name = f"MD{start+step*i}"
            if record(raw, page, name)[-1][22] != f"LW{word+i}":
                raise ValueError("Unexpected status line")
            edits.append(local_status_edit(raw, page, name, word+i, labels, labels+warnings))
    out = replace_records(raw, edits)
    if (macro_mirrors(out) != [macro, macro] or transfers(raw) != transfers(out)
            or read_project_header(raw) != read_project_header(out)
            or validate_alarm_catalog(raw)["names"] != validate_alarm_catalog(out)["names"]):
        raise ValueError("Unexpected panel section")
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("plc", "panel", "destination"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    pdw = build_plc(checked(args.plc, CANDIDATE))
    skm = build_panel(checked(args.panel, PANEL))
    args.destination.mkdir()
    for ext, raw in (("pdw", pdw), ("skm", skm)):
        path = args.destination / ("Oshsky_Manual_Notice_OFFLINE." + ext)
        with path.open("xb") as f:
            f.write(raw)
        if path.read_bytes() != raw:
            raise ValueError("Output differs")
        print(ext, len(raw), hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Do not run with -O")
    main()

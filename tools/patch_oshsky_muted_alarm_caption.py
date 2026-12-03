"""Change only Main's active-alarm/muted caption in the saved Oshsky HMI.

The native page/object must be identified locally; no layout, macro, command,
alarm or sound behavior is changed. Write a separate SKM for native validation.
"""
import argparse
import hashlib
from pathlib import Path
import re

from build_native_merge_r16 import macro_mirrors
from build_oshsky_selective_hmi import qs, record, word
from verify_oshsky_reset_hmi_words import verify
from prepare_telemetry_hmi_r19 import replace_records

SOURCE = "e025e0313f8fe26c278778d410fb55aaeba0af9d64dc0eada3b84d39420f1971"
OLD = "Звук отключён"
NEW = "Есть авария. Звук отключён"


def caption_properties(values):
    if len(values) < 81 or values[22] != "LW800" or not values[23].startswith("LW800#"):
        raise ValueError("Expected the Main alarm-state display bound to LW800")
    states = int(values[24])
    if not 4 <= states <= 32 or len(values) != 81 + 22 * states:
        raise ValueError("Unrecognized native multistate text schema")
    slots = [81 + 7 * states + 15 * 3 + 1 + 3 * i for i in range(5)]
    if any(values[i] != OLD for i in slots):
        raise ValueError("Expected the five saved muted-alarm text variants in state3")
    output = list(values)
    for index in slots:
        output[index] = NEW
    return output


def build(raw, page, name):
    if hashlib.sha256(raw).hexdigest() != SOURCE:
        raise ValueError("Expected the saved 03.12 Oshsky r1f; preserve newer edits")
    mirrors = macro_mirrors(raw)
    if mirrors[0] != mirrors[1]:
        raise ValueError("Native macro mirrors differ")
    c = re.sub(r"\s+", "", mirrors[0][4:].decode("utf-16-be"))
    assignments = re.findall(r"LocalWord\[800\]=([^;]+);", c)
    if len(assignments) != 1 or "current==0u?1:(alarm_muted?3:2)" not in assignments[0]:
        raise ValueError("State3 must mean active alarm AND muted in the actual macro")
    start, _, begin, end, values = record(raw, page, name)
    updated = caption_properties(values)
    encoded = word(len(updated)) + b"".join(qs(v) for v in updated)
    # The longer text moves native sections addressed by absolute pointers.
    output = replace_records(raw, [(start + begin, raw[start + begin:start + end], encoded)])
    if macro_mirrors(output) != mirrors:
        raise ValueError("Caption edit changed native macros")
    verify(output)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--page", type=int, required=True)
    parser.add_argument("--object", required=True, dest="name")
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink() or args.output.suffix.lower() != ".skm":
        parser.error("Write a new .skm; never overwrite a saved project")
    output = build(args.source.read_bytes(), args.page, args.name)
    with args.output.open("xb") as destination:
        destination.write(output)
    print(NEW)
    print(len(output), hashlib.sha256(output).hexdigest())

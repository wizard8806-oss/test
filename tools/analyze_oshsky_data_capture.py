"""Describe cached OPC observations without inferring a transport failure cause.

Input: the existing observer's JSONL {at, items:[{item,value,quality,error,time}]},
a JSON array of those rows, or a JSON object containing samples. No OPC, network
or device connection is made by this tool. Times must include a UTC offset.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path


CORE = ("MapVersion", "PlcSchemaVersion", "PlcAliveCounter")
ITEMS = CORE + (
    "RemoteAliveCounter", "StationMode", "PumpRunOutputMask", "PressureSourceOK",
    "ResetVersion", "ResetTicket", "ResetPhase", "ResetDrive",
    "Vfd1FaultSequence", "Vfd1FaultOwnFresh", "Vfd1FaultConfirmed",
)


def instant(value):
    if not isinstance(value, str):
        raise ValueError("Observation 'at' must be an ISO timestamp with an offset")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("Observation 'at' has no UTC offset")
    return result.astimezone(timezone.utc)


def load_samples(path):
    text = Path(path).read_text(encoding="utf-8-sig")
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        # A live JSONL copy can end midway through its last append. Preserve
        # that fact; malformed complete lines must never disappear silently.
        rows, incomplete = [], False
        lines = text.splitlines(keepends=True)
        for number, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                if number == len(lines) and not line.endswith(("\n", "\r")):
                    incomplete = True
                else:
                    raise ValueError(f"Invalid JSONL at line {number}") from exc
        return rows, incomplete
    if isinstance(value, dict) and "samples" in value:
        value = value["samples"]
    elif isinstance(value, dict):
        value = [value]
    if not isinstance(value, list):
        raise ValueError("Expected samples, an array or JSONL observations")
    return value, False


def integer(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def good(item):
    quality = integer(item.get("quality"))
    error = item.get("error")
    try:
        if isinstance(error, str):
            error = int(error, 16) if error.lower().startswith("0x") else int(error)
    except ValueError:
        return False
    # A missing HRESULT is not proof of a failed read. Its absence is also
    # retained in the output, separately from the reported OPC quality.
    return quality is not None and (quality & 0xC0) == 0xC0 and error in (None, 0)


def analyze(samples, prefix="codex.Device1.", max_gap_seconds=4.0):
    if max_gap_seconds <= 0:
        raise ValueError("max_gap_seconds must be positive")
    observations, gaps, clock_issues = [], [], []
    previous_time = last_heartbeat = progress_time = None
    observed_change = False
    counts = Counter()
    for index, sample in enumerate(samples):
        if not isinstance(sample, dict) or not isinstance(sample.get("items"), list):
            raise ValueError(f"Sample {index + 1} has no items array")
        at = instant(sample.get("at"))
        continuous = True
        if previous_time is not None:
            delta = (at - previous_time).total_seconds()
            if delta <= 0:
                clock_issues.append({"sample": index + 1, "at": at.isoformat(),
                                     "previous_at": previous_time.isoformat()})
                continuous = False
            elif delta > max_gap_seconds:
                gaps.append({"after": previous_time.isoformat(), "before": at.isoformat(),
                             "seconds": delta})
                continuous = False
        previous_time = at
        values = {}
        for item in sample["items"]:
            address = item.get("item", "")
            if not isinstance(address, str) or not address.startswith(prefix):
                continue
            name = address[len(prefix):]
            if name not in ITEMS:
                continue
            if name in values:
                raise ValueError(f"Duplicate {address} in sample {index + 1}")
            values[name] = item
        missing = [name for name in CORE if name not in values]
        bad = [name for name in CORE if name in values and not good(values[name])]
        core = "bad" if bad else "missing" if missing else "good"
        heartbeat = integer(values.get("PlcAliveCounter", {}).get("value"))
        if heartbeat is not None and not 0 <= heartbeat <= 65535:
            heartbeat = None
        if core != "good" or heartbeat is None or not continuous:
            last_heartbeat = progress_time = None
            observed_change = False
        movement = "unavailable"
        unchanged = None
        if core == "good" and heartbeat is not None:
            if last_heartbeat is None:
                progress_time, movement = at, "first_good"
            elif heartbeat != last_heartbeat:
                progress_time, movement, observed_change = at, "changed", True
            else:
                movement = "unchanged"
            last_heartbeat = heartbeat
            unchanged = (at - progress_time).total_seconds()
        contract = None
        if all(name in values and good(values[name]) for name in CORE[:2]):
            contract = (integer(values["MapVersion"].get("value")) == 32 and
                        integer(values["PlcSchemaVersion"].get("value")) == 27110)
        counts[core] += 1
        observations.append({
            "at_utc": at.isoformat(), "core_quality": core,
            "missing_core_items": missing, "bad_core_items": bad,
            "contract_matches_oshsky": contract,
            "heartbeat": heartbeat, "heartbeat_observation": movement,
            "seconds_since_observed_change_or_first_good": unchanged,
            "change_observed_in_this_continuous_good_run": observed_change,
            "items": {name: {k: item.get(k) for k in ("value", "quality", "error", "time")}
                      for name, item in values.items()},
        })
    return {
        "scope": "Cached OPC observations; no PLC commands or transport-cause inference",
        "item_prefix": prefix, "sample_count": len(observations),
        "core_quality_counts": dict(counts),
        "max_gap_seconds": max_gap_seconds,
        "sampling_gaps": gaps, "nonincreasing_observation_times": clock_issues,
        "limits": [
            "Vfd1FaultSequence is not PlcAliveCounter",
            "A sampling gap is unobserved time, not a proven connection failure",
            "A first GOOD sample does not prove heartbeat progress after recovery",
            "Counter changes do not identify a modem, Gateway or PLC fault cause",
            "SCADA confirmation state and transport events require synchronized separate evidence",
        ],
        "observations": observations,
    }


def add_radio_observations(report, samples, max_gap_seconds=4.0):
    """Join only an earlier radio observation; never interpolate an outage."""
    if max_gap_seconds <= 0:
        raise ValueError("radio max_gap_seconds must be positive")
    timed = []
    for sample in samples:
        if not isinstance(sample, dict) or "radio" not in sample:
            raise ValueError("Expected radio publication observations from Watch-OshskyRadioSnapshot.ps1")
        timed.append((instant(sample.get("at")), sample))
    timed.sort(key=lambda row: row[0])
    times = [at for at, _ in timed]
    for row in report["observations"]:
        at = instant(row["at_utc"])
        index = bisect_right(times, at) - 1
        observation = None
        if index >= 0:
            seen, radio = timed[index]
            age = (at - seen).total_seconds()
            observation = {
                "observed_at_utc": seen.isoformat(), "observation_age_seconds": age,
                "within_capture_continuity": age <= max_gap_seconds,
                "radio": radio.get("radio"),
                "radio_read_error": radio.get("radio_read_error"),
                "collector_status": radio.get("collector_status"),
                "status_read_error": radio.get("status_read_error"),
            }
        row["radio_at_or_before"] = observation
    report["radio_sample_count"] = len(timed)
    report["limits"].append(
        "Radio publication freshness, modem state and PLC process freshness are separate observations")
    return report


def add_plc_observations(report, samples, max_gap_seconds=4.0):
    """Attach the independent FATEK observer, keeping its R2840 distinct."""
    if max_gap_seconds <= 0:
        raise ValueError("PLC max_gap_seconds must be positive")
    timed = []
    previous_time = previous_heart = None
    for sample in samples:
        if not isinstance(sample, dict) or not ({"values", "error"} & sample.keys()):
            raise ValueError("Expected direct FATEK observations with values or error")
        at = instant(sample.get("at"))
        values = sample.get("values") or {}
        if not isinstance(values, dict):
            raise ValueError("Direct PLC values must be an object")
        heart = integer(values.get("R02840"))
        error = sample.get("error")
        movement = "unavailable"
        if heart is None or not 0 <= heart <= 65535 or error not in (None, 0, "0", "0x00000000"):
            heart = previous_heart = None
        else:
            continuous = previous_time is not None and 0 < (at - previous_time).total_seconds() <= max_gap_seconds
            if not continuous or previous_heart is None:
                movement = "first_good"
            else:
                movement = "changed" if previous_heart != heart else "unchanged"
            previous_heart = heart
        previous_time = at
        timed.append((at, {"heartbeat": heart, "heartbeat_observation": movement,
                           "read_error": error, "values": values}))
    timed.sort(key=lambda row: row[0])
    times = [at for at, _ in timed]
    for row in report["observations"]:
        at = instant(row["at_utc"])
        index = bisect_right(times, at) - 1
        observation = None
        if index >= 0:
            seen, plc = timed[index]
            age = (at - seen).total_seconds()
            observation = dict(plc, observed_at_utc=seen.isoformat(),
                               observation_age_seconds=age,
                               within_capture_continuity=age <= max_gap_seconds)
        row["plc_at_or_before"] = observation
    report["plc_sample_count"] = len(timed)
    report["limits"].append(
        "Direct R02840 comes from the existing FATEK reader; this analyzer does not open the COM port or validate serial frames")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="?", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--prefix", default="codex.Device1.")
    parser.add_argument("--radio", type=Path, help="Passive radio snapshot JSONL from the same time window")
    parser.add_argument("--plc", type=Path, help="Existing read-only FATEK JSONL {at,values:{R02840:...}}")
    parser.add_argument("--max-gap-seconds", type=float, default=4.0,
                        help="Continuity limit for this recording, not a SCADA freshness setting")
    parser.add_argument("--items", action="store_true", help="Print items for the existing cache observer")
    args = parser.parse_args()
    if args.items:
        print(json.dumps([args.prefix + name for name in ITEMS], indent=2))
        return
    if args.input is None:
        parser.error("input is required unless --items is used")
    if args.output is not None and args.input.resolve() == args.output.resolve():
        parser.error("output must differ from the input recording")
    samples, incomplete = load_samples(args.input)
    result = analyze(samples, args.prefix, args.max_gap_seconds)
    result["incomplete_last_jsonl_line"] = incomplete
    if args.radio is not None:
        if args.output is not None and args.radio.resolve() == args.output.resolve():
            parser.error("output must differ from the radio recording")
        radio, radio_incomplete = load_samples(args.radio)
        add_radio_observations(result, radio, args.max_gap_seconds)
        result["incomplete_last_radio_jsonl_line"] = radio_incomplete
    if args.plc is not None:
        if args.output is not None and args.plc.resolve() == args.output.resolve():
            parser.error("output must differ from the direct PLC recording")
        plc, plc_incomplete = load_samples(args.plc)
        add_plc_observations(result, plc, args.max_gap_seconds)
        result["incomplete_last_plc_jsonl_line"] = plc_incomplete
    if args.output is None:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({key: result[key] for key in (
            "sample_count", "core_quality_counts", "sampling_gaps",
            "nonincreasing_observation_times", "incomplete_last_jsonl_line")},
            ensure_ascii=False))


if __name__ == "__main__":
    main()

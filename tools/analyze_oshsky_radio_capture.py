"""Describe saved Watch-OshskyRadioSnapshot observations without device access.

Repeated file reads, distinct publications, and observed unavailability episodes
are different counts. No network, serial port, task or installed file is used.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from collections import Counter
import json
import math
from pathlib import Path
import re

from analyze_oshsky_data_capture import instant, integer, load_samples


def remember_command(row, recorded):
    # This is the last failure, not necessarily the latest publication.
    # The transport record has no RUN/SEQ, so never auto-join it here.
    detail = row.get("last_failure")
    item = detail.get("command") if isinstance(detail, dict) else None
    if item is None:
        return
    if not isinstance(item, dict):
        raise ValueError("Invalid retained command")
    run, seq = item.get("run_id"), integer(item.get("sequence"))
    cmd, status = integer(item.get("cmd")), item.get("status")
    if (not isinstance(run, str) or not re.fullmatch(r"[a-fA-F0-9]{32}", run)
            or seq is None or seq < 1 or cmd not in (78, 123, 131, 148)
            or status not in ("MODEM_AUTH_REQUIRED", "MODEM_AUTH_REJECTED",
                              "MODEM_COMMAND_ERROR", f"MODEM_TIMEOUT_CMD{cmd}")):
        raise ValueError("Invalid retained command fields")
    key = (run.lower(), seq)
    event = dict(run_id=key[0], sequence=seq, cmd=cmd, status=status,
                 utc=instant(item.get("utc")).isoformat())
    if recorded.setdefault(key, event) != event:
        raise ValueError("Conflicting command records for one publication")


def analyze(samples, freshness_seconds=15, max_gap_seconds=5, *, missing_run=False):
    for limit in (freshness_seconds, max_gap_seconds):
        if not math.isfinite(limit) or limit <= 0:
            raise ValueError("Time limits must be finite and positive")
    states = Counter()
    publications, by_key, fingerprints = [], {}, {}
    episodes, gaps = [], []
    sequence_gaps, recorded = [], {}
    previous_at = previous_publication = episode = None
    unknown = stale = unmatched = count = 0
    maximum_age = None

    def finish(reason, recovered_at=None):
        nonlocal episode
        if episode is not None:
            episode["end_reason"] = reason
            if recovered_at is not None:
                episode["first_fresh_seen"] = recovered_at.isoformat()
                episode["observed_recovery_elapsed_seconds"] = (
                    recovered_at - instant(episode["first_seen"])).total_seconds()
            episode["states"] = sorted(episode["states"])
            episode["kinds"] = sorted(episode["kinds"])
            episodes.append(episode)
            episode = None

    for row in samples:
        if not isinstance(row, dict):
            raise ValueError("Expected observation objects")
        at = instant(row.get("at"))
        if previous_at is not None:
            elapsed = (at - previous_at).total_seconds()
            if elapsed < 0:
                raise ValueError("Observation clock moved backwards")
            if elapsed > max_gap_seconds:
                gaps.append({"from": previous_at.isoformat(), "to": at.isoformat(),
                             "seconds": elapsed})
                finish("sampling_gap")
        previous_at = at
        count += 1
        remember_command(row, recorded)
        radio = row.get("radio")
        if row.get("radio_read_error") or radio is None:
            unknown += 1
            finish("unknown_observation")
            continue
        if not isinstance(radio, dict) or radio.get("source") != "SERVICE":
            raise ValueError("Expected a SERVICE radio snapshot")
        run = radio.get("run_id")
        if not (missing_run and run is None) and not (isinstance(run, str) and re.fullmatch(r"[a-fA-F0-9]{32}", run)):
            raise ValueError("Invalid publisher run identifier")
        values = [integer(radio.get(k)) for k in (
            "sequence", "published_epoch", "sample_epoch", "state",
            "csq_raw", "rat_raw", "millivolts")]
        if any(value is None for value in values):
            raise ValueError("Expected integer snapshot fields")
        seq, published, sample, state, *_ = values
        if seq < 1 or published < 0 or not 0 <= sample <= published or not 0 <= state <= 5:
            raise ValueError("Invalid snapshot range or sample/publication clock")
        if published > at.timestamp() + 1:
            raise ValueError("Publication clock is ahead of the observation")
        key = (run.lower() if run is not None else None, seq)
        fingerprint = tuple(values[1:])
        if key in fingerprints and fingerprints[key] != fingerprint:
            raise ValueError("One publication identity has conflicting payloads")
        if key in by_key and by_key[key] is not previous_publication:
            raise ValueError("An older publication reappeared")
        if key not in by_key:
            pub = {"run_id": key[0], "sequence": seq, "state": state,
                   "published_epoch": published, "sample_epoch": sample,
                   "first_seen": at.isoformat(), "last_seen": at.isoformat(),
                   "observation_count": 0, "status_codes_by_time": []}
            if sample:
                pub["sample_to_publication_seconds"] = published - sample
            if previous_publication is not None and previous_publication["run_id"] == key[0]:
                old = previous_publication
                if seq <= old["sequence"] or published < old["published_epoch"]:
                    raise ValueError("Publisher sequence or clock moved backwards")
                if seq == old["sequence"] + 1:
                    old["next_publication_seconds"] = published - old["published_epoch"]
                elif run is not None:
                    sequence_gaps.append(dict(run_id=key[0], first_missing=old["sequence"] + 1,
                                              last_missing=seq - 1, count=seq - old["sequence"] - 1))
                    finish("sequence_gap")
            elif previous_publication is not None:
                finish("publisher_changed")
            by_key[key] = pub
            fingerprints[key] = fingerprint
            publications.append(pub)
            previous_publication = pub
        pub = by_key[key]
        pub["last_seen"] = at.isoformat()
        pub["observation_count"] += 1
        states[str(state)] += 1

        # radio.txt and status are separate writes. Retain a status code only
        # when its own timestamp is consistent with this publication epoch.
        status = row.get("collector_status") or {}
        code = status.get("STATUS") if isinstance(status, dict) else None
        matched = False
        if isinstance(code, str) and re.fullmatch(r"[A-Z0-9_]{1,80}", code):
            try:
                offset = instant(status.get("UTC")).timestamp() - published
                matched = 0 <= offset < 2
            except ValueError:
                pass
        if matched:
            if code not in pub["status_codes_by_time"]:
                pub["status_codes_by_time"].append(code)
        else:
            unmatched += 1

        age = at.timestamp() - sample if sample else None
        if age is not None:
            maximum_age = age if maximum_age is None else max(maximum_age, age)
        kind = ("failure_state" if state != 0 else "missing_sample" if age is None
                else "stale_success" if age > freshness_seconds else None)
        if kind == "stale_success":
            stale += 1
        if kind is None:
            finish("fresh_observation", at)
        else:
            if episode is None:
                episode = {"first_seen": at.isoformat(), "last_seen": at.isoformat(),
                           "observation_count": 0, "states": set(), "kinds": set()}
            episode["last_seen"] = at.isoformat()
            episode["observation_count"] += 1
            episode["states"].add(state)
            episode["kinds"].add(kind)
    finish("capture_end")
    return {
        "observation_count": count, "unknown_observations": unknown,
        "state_observation_counts": dict(states), "publication_count": len(publications),
        "stale_success_observations": stale, "maximum_sample_age_seconds": maximum_age,
        "unmatched_status_observations": unmatched,
        "freshness_seconds": freshness_seconds, "max_gap_seconds": max_gap_seconds,
        "sampling_gaps": gaps, "sequence_gaps": sequence_gaps, "publications": publications,
        "retained_commands": [dict(event, publication_observed=key in by_key)
                              for key, event in recorded.items()],
        "unavailable_episodes": episodes,
        "limits": [
            "Observed episodes and file reads are not counts of physical modem outages",
            "Sampling gaps and read errors do not establish continuous unavailability or recovery",
            "Status matching uses timestamps; the two files are not an atomic snapshot",
            "A missing sequence is unobserved. A retained failure may predate the recording.",
            "Publication timing alone does not locate a failure in Main, cloud, modem or PLC",
        ],
    }


def load_legacy_csv(path):
    """Read the eight integers saved by svc.ps1. This capture omitted run and status."""
    rows = []
    fields = ("sequence", "published_epoch", "sample_epoch", "state",
              "csq_raw", "rat_raw", "millivolts")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for number, cells in enumerate(csv.reader(stream), 1):
            if len(cells) != 8:
                raise ValueError(f"Expected eight fields in CSV row {number}")
            at, *values = map(int, cells)
            rows.append({"at": datetime.fromtimestamp(at, timezone.utc).isoformat(),
                         "radio": {"source": "SERVICE", **dict(zip(fields, values))}})
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--freshness-seconds", type=float, default=15)
    parser.add_argument("--max-gap-seconds", type=float, default=5)
    parser.add_argument("--legacy-csv", action="store_true", help="Eight-field svc.ps1 capture without publisher ID or detailed status")
    args = parser.parse_args(argv)
    if args.output is not None and (args.output.resolve() == args.input.resolve() or args.output.exists()):
        parser.error("output must be a new file, separate from the recording")
    try:
        if args.legacy_csv:
            samples, incomplete = load_legacy_csv(args.input), None
        else:
            samples, incomplete = load_samples(args.input)
        result = analyze(samples, args.freshness_seconds, args.max_gap_seconds, missing_run=args.legacy_csv)
        if args.legacy_csv:
            result["limits"].append("Publisher ID and status were not recorded. Counts use unique observed sequence numbers; publisher continuity is unverified.")
        result["incomplete_last_jsonl_line"] = incomplete
        body = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        if args.output is None:
            print(body, end="")
        else:
            with args.output.open("x", encoding="utf-8") as stream:
                stream.write(body)
            print(json.dumps({k: result[k] for k in (
                "observation_count", "publication_count", "unknown_observations",
                "stale_success_observations", "maximum_sample_age_seconds")}))
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()

"""Check what passive Service observations do and do not establish."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

from analyze_oshsky_radio_capture import analyze, main


BASE = datetime(2026, 12, 5, 18, 0, tzinfo=timezone.utc)
EPOCH = int(BASE.timestamp())


def observation(second, seq=1, state=0, published=0, sample=0,
                code="OK", status_at=None, run="a" * 32):
    return {
        "at": (BASE + timedelta(seconds=second)).isoformat(),
        "radio": {"source": "SERVICE", "run_id": run, "sequence": seq,
                  "published_epoch": EPOCH + published,
                  "sample_epoch": EPOCH + sample if state == 0 else 0,
                  "state": state, "csq_raw": 20, "rat_raw": 4,
                  "millivolts": 11700},
        "collector_status": {"STATUS": code,
                             "UTC": (BASE + timedelta(seconds=published if status_at is None else status_at)).isoformat()},
    }


class RadioCaptureTests(unittest.TestCase):
    def test_missing_686_and_688_do_not_define_recovery_time(self):
        rows = [observation(0, 685), observation(2, 687, 2, 2, code="MODEM_TIMEOUT_CMD148"),
                observation(4, 689, published=4, sample=4)]
        for row in rows[1:]:
            row["last_failure"] = {"command": {
                "utc": (BASE + timedelta(seconds=2)).isoformat(), "run_id": "a"*32,
                "sequence": 687, "cmd": 148, "status": "MODEM_TIMEOUT_CMD148"},
                "transport": {"cmd": 131, "elapsed_ms": 8033}}
        result = analyze(rows)
        self.assertEqual([g["first_missing"] for g in result["sequence_gaps"]], [686, 688])
        self.assertEqual(result["sampling_gaps"], [])
        self.assertEqual(result["unavailable_episodes"][0]["end_reason"], "sequence_gap")
        self.assertNotIn("observed_recovery_elapsed_seconds", result["unavailable_episodes"][0])
        self.assertEqual(len(result["retained_commands"]), 1)
        self.assertTrue(result["retained_commands"][0]["publication_observed"])
        self.assertNotIn("elapsed_ms", result["retained_commands"][0])
        self.assertEqual(result["publications"][-1]["state"], 0)

    def test_prior_failure_is_not_current_even_with_the_same_sequence(self):
        row = observation(1)
        row["last_failure"] = {"command": {"utc": BASE.isoformat(), "run_id": "b"*32,
                                            "sequence": 1, "cmd": 148, "status": "MODEM_TIMEOUT_CMD148"}}
        result = analyze([row])
        self.assertFalse(result["retained_commands"][0]["publication_observed"])
        self.assertEqual(result["unavailable_episodes"], [])
        row["last_failure"]["command"]["status"] = "MODEM_TIMEOUT_CMD131"
        with self.assertRaisesRegex(ValueError, "command fields"):
            analyze([row])

    def test_publisher_restart_does_not_establish_recovery(self):
        result = analyze([observation(0, 11, state=2), observation(1, run="b"*32)])
        self.assertEqual(result["sequence_gaps"], [])
        self.assertEqual(result["unavailable_episodes"][0]["end_reason"], "publisher_changed")

    def test_old_publication_returning_after_newer_one_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "older publication"):
            analyze([observation(0), observation(1, 2), observation(2)])

    def test_legacy_csv_preserves_missing_metadata_and_repeated_publications(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "service.csv"
            output = Path(directory) / "analysis.json"
            source.write_text(f"{EPOCH},7,{EPOCH},0,2,-1,-1,-1\n"
                              f"{EPOCH+2},7,{EPOCH},0,2,-1,-1,-1\n")
            with redirect_stdout(StringIO()):
                main([str(source), "--legacy-csv", "--output", str(output)])
            result = json.loads(output.read_text())
            self.assertEqual(result["publication_count"], 1)
            self.assertEqual(result["unmatched_status_observations"], 2)
            self.assertIsNone(result["publications"][0]["run_id"])
            self.assertEqual(result["publications"][0]["status_codes_by_time"], [])

    def test_repeated_failure_reads_are_one_publication_and_one_observed_episode(self):
        rows = [observation(i, state=2, code="MODEM_TIMEOUT_CMD131")
                for i in range(0, 30, 2)]
        rows.append(observation(34, 2, published=34, sample=33))
        result = analyze(rows, max_gap_seconds=6)
        self.assertEqual(result["state_observation_counts"], {"2": 15, "0": 1})
        self.assertEqual(result["publication_count"], 2)
        self.assertEqual(len(result["unavailable_episodes"]), 1)
        episode = result["unavailable_episodes"][0]
        self.assertEqual(episode["end_reason"], "fresh_observation")
        self.assertEqual(episode["observed_recovery_elapsed_seconds"], 34)
        self.assertEqual(result["publications"][0]["next_publication_seconds"], 34)

    def test_state_zero_can_be_stale_and_completion_does_not_refresh_sample(self):
        result = analyze([observation(20, published=18)], freshness_seconds=15)
        self.assertEqual(result["stale_success_observations"], 1)
        self.assertEqual(result["maximum_sample_age_seconds"], 20)
        self.assertEqual(result["publications"][0]["sample_to_publication_seconds"], 18)
        self.assertEqual(result["unavailable_episodes"][0]["kinds"], ["stale_success"])

    def test_file_status_is_not_attributed_to_a_different_publication_time(self):
        row = observation(12, state=4, published=10,
                          code="MODEM_PASSWORD_REJECTED", status_at=0)
        row["collector_status"]["IMEI"] = "private-identifier"
        result = analyze([row])
        self.assertEqual(result["unmatched_status_observations"], 1)
        self.assertEqual(result["publications"][0]["status_codes_by_time"], [])
        self.assertNotIn("private-identifier", str(result))

    def test_sampling_gap_does_not_establish_continuous_outage_or_recovery(self):
        result = analyze([observation(0, state=2),
                          observation(40, 2, published=40, sample=40)])
        self.assertEqual(len(result["sampling_gaps"]), 1)
        episode = result["unavailable_episodes"][0]
        self.assertEqual(episode["end_reason"], "sampling_gap")
        self.assertNotIn("observed_recovery_elapsed_seconds", episode)

    def test_read_error_is_unknown_not_fresh_or_a_new_modem_failure(self):
        row = {"at": (BASE + timedelta(seconds=2)).isoformat(),
               "radio": None, "radio_read_error": "IOException"}
        result = analyze([observation(0, state=2), row,
                          observation(4, 2, published=4, sample=4)])
        self.assertEqual(result["unknown_observations"], 1)
        self.assertEqual(result["unavailable_episodes"][0]["end_reason"], "unknown_observation")

    def test_same_sequence_from_another_run_is_a_different_publication(self):
        result = analyze([observation(0), observation(2, published=2,
                          sample=2, run="b" * 32)])
        self.assertEqual(result["publication_count"], 2)
        self.assertNotIn("next_publication_seconds", result["publications"][0])

    def test_clock_reversal_and_changed_publication_payload_are_rejected(self):
        with self.assertRaises(ValueError):
            analyze([observation(2), observation(1)])
        with self.assertRaises(ValueError):
            analyze([observation(0), observation(2, state=2)])

    def test_invalid_limits_and_future_sample_are_rejected(self):
        for value in (0, -1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                analyze([], freshness_seconds=value)
        with self.assertRaises(ValueError):
            analyze([observation(0, sample=1)])

    def test_cli_reads_saved_jsonl_keeps_recording_and_marks_partial_last_row(self):
        with tempfile.TemporaryDirectory() as folder:
            source, output = Path(folder) / "capture.jsonl", Path(folder) / "analysis.json"
            raw = json.dumps(observation(0)) + '\n{"at":'
            source.write_text(raw)
            with redirect_stdout(StringIO()):
                main([str(source), "--output", str(output)])
            result = json.loads(output.read_text())
            self.assertEqual(source.read_text(), raw)
            self.assertEqual(result["publication_count"], 1)
            self.assertTrue(result["incomplete_last_jsonl_line"])

    def test_cli_never_overwrites_recording_or_existing_result(self):
        with tempfile.TemporaryDirectory() as folder:
            source, output = Path(folder) / "capture.json", Path(folder) / "analysis.json"
            source.write_text(json.dumps([observation(0)]))
            output.write_text("keep this result")
            original = source.read_bytes()
            for target in (source, output):
                with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as caught:
                    main([str(source), "--output", str(target)])
                self.assertEqual(caught.exception.code, 2)
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(output.read_text(), "keep this result")


if __name__ == "__main__":
    unittest.main()

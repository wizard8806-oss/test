"""Keep missing telemetry and actual OPC BAD distinct in an offline report."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from analyze_oshsky_data_capture import add_plc_observations, add_radio_observations, analyze, load_samples


def sample(second, heart=10, quality=192, own=1, error="0x00000000"):
    at = datetime(2026, 12, 4, 16, 0, tzinfo=timezone.utc) + timedelta(seconds=second)
    values = {"MapVersion": 32, "PlcSchemaVersion": 27110,
              "PlcAliveCounter": heart, "Vfd1FaultSequence": own}
    return {"at": at.isoformat(), "items": [
        {"item": "codex.Device1." + name, "value": value,
         "quality": quality, "error": error, "time": at.isoformat()}
        for name, value in values.items()]}


class CaptureTests(unittest.TestCase):
    def test_bad_and_first_recovered_good_do_not_prove_heartbeat_progress(self):
        result = analyze([sample(0, 10), sample(2, 10, 0), sample(4, 11), sample(6, 12)])
        rows = result["observations"]
        self.assertEqual([r["core_quality"] for r in rows], ["good", "bad", "good", "good"])
        self.assertEqual(rows[2]["heartbeat_observation"], "first_good")
        self.assertFalse(rows[2]["change_observed_in_this_continuous_good_run"])
        self.assertEqual(rows[3]["heartbeat_observation"], "changed")

    def test_drive_sequence_cannot_substitute_for_common_heartbeat(self):
        rows = analyze([sample(0, 10, own=20), sample(2, 10, own=21), sample(4, 10, own=22)])["observations"]
        self.assertEqual(rows[-1]["heartbeat_observation"], "unchanged")
        self.assertEqual(rows[-1]["seconds_since_observed_change_or_first_good"], 4)
        self.assertFalse(rows[-1]["change_observed_in_this_continuous_good_run"])

    def test_missing_heartbeat_stays_unknown_even_with_drive_sequence(self):
        row = sample(0)
        row["items"] = [i for i in row["items"] if not i["item"].endswith(".PlcAliveCounter")]
        result = analyze([row])["observations"][0]
        self.assertEqual(result["core_quality"], "missing")
        self.assertEqual(result["missing_core_items"], ["PlcAliveCounter"])
        self.assertIsNone(result["heartbeat"])

    def test_recording_gap_is_not_reported_as_a_stalled_counter(self):
        result = analyze([sample(0, 10), sample(30, 10)])
        self.assertEqual(result["sampling_gaps"][0]["seconds"], 30)
        self.assertEqual(result["observations"][-1]["heartbeat_observation"], "first_good")
        self.assertEqual(result["observations"][-1]["seconds_since_observed_change_or_first_good"], 0)

    def test_wrap_is_a_change_without_inventing_a_cpu_restart(self):
        result = analyze([sample(0, 65535), sample(2, 0)])["observations"][-1]
        self.assertEqual(result["heartbeat_observation"], "changed")

    def test_hresult_error_is_retained_even_if_reported_quality_is_good(self):
        result = analyze([sample(0, error="0x80004005")])["observations"][0]
        self.assertEqual(result["core_quality"], "bad")
        self.assertEqual(result["items"]["PlcAliveCounter"]["error"], "0x80004005")

    def test_clock_rollback_breaks_continuity(self):
        result = analyze([sample(2), sample(0)])
        self.assertEqual(len(result["nonincreasing_observation_times"]), 1)
        self.assertEqual(result["observations"][-1]["heartbeat_observation"], "first_good")

    def test_naive_time_is_rejected(self):
        row = sample(0)
        row["at"] = "2026-12-04T19:00:00"
        with self.assertRaisesRegex(ValueError, "UTC offset"):
            analyze([row])

    def test_wrong_contract_is_separate_from_opc_quality(self):
        row = sample(0)
        row["items"][0]["value"] = 99
        result = analyze([row])["observations"][0]
        self.assertEqual(result["core_quality"], "good")
        self.assertFalse(result["contract_matches_oshsky"])

    def test_duplicate_items_are_not_silently_overwritten(self):
        row = sample(0)
        row["items"].append(dict(row["items"][0]))
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            analyze([row])

    def test_reading_live_jsonl_can_report_an_incomplete_last_append(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "observer.jsonl"
            path.write_text(json.dumps(sample(0)) + '\n{"at":', encoding="utf-8")
            rows, incomplete = load_samples(path)
            self.assertEqual(len(rows), 1)
            self.assertTrue(incomplete)
            path.write_text('{broken}\n' + json.dumps(sample(2)), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "line 1"):
                load_samples(path)

    def test_radio_join_never_uses_a_future_observation(self):
        rows = [sample(1), sample(3)]
        radio = [{"at": sample(t)["at"], "radio": {"sequence": t}} for t in (0, 2)]
        report = add_radio_observations(analyze(rows), radio)
        self.assertEqual([r["radio_at_or_before"]["radio"]["sequence"]
                          for r in report["observations"]], [0, 2])

    def test_old_or_failed_radio_observation_stays_explicit(self):
        report = analyze([sample(30, quality=0)])
        radio = [{"at": sample(0)["at"], "radio": None, "radio_read_error": "FileNotFoundException",
                  "collector_status": {"matches_expected_suffix": False}}]
        row = add_radio_observations(report, radio)["observations"][0]
        self.assertEqual(row["core_quality"], "bad")
        self.assertFalse(row["radio_at_or_before"]["within_capture_continuity"])
        self.assertIsNone(row["radio_at_or_before"]["radio"])
        self.assertFalse(row["radio_at_or_before"]["collector_status"]["matches_expected_suffix"])

    def test_radio_is_unknown_before_its_recording_starts(self):
        report = analyze([sample(0)])
        radio = [{"at": sample(2)["at"], "radio": {"state": 0}}]
        self.assertIsNone(add_radio_observations(report, radio)["observations"][0]["radio_at_or_before"])

    def test_independent_plc_counter_can_move_while_opc_is_bad(self):
        report = analyze([sample(2, quality=0)])
        plc = [{"at": sample(t)["at"], "values": {"R02840": value}}
               for t, value in [(0, 100), (2, 101)]]
        row = add_plc_observations(report, plc)["observations"][0]
        self.assertEqual(row["core_quality"], "bad")
        self.assertEqual(row["plc_at_or_before"]["heartbeat"], 101)
        self.assertEqual(row["plc_at_or_before"]["heartbeat_observation"], "changed")

    def test_direct_plc_recording_gap_does_not_prove_counter_stall(self):
        report = analyze([sample(30)])
        plc = [{"at": sample(t)["at"], "values": {"R02840": 100}} for t in (0, 30)]
        row = add_plc_observations(report, plc)["observations"][0]
        self.assertEqual(row["plc_at_or_before"]["heartbeat_observation"], "first_good")

    def test_direct_plc_read_failure_is_not_filled_from_opc(self):
        report = analyze([sample(2, 123)])
        plc = [{"at": sample(0)["at"], "values": {"R02840": 100}},
               {"at": sample(2)["at"], "error": "Timeout"}]
        row = add_plc_observations(report, plc)["observations"][0]
        self.assertEqual(row["heartbeat"], 123)
        self.assertIsNone(row["plc_at_or_before"]["heartbeat"])
        self.assertEqual(row["plc_at_or_before"]["heartbeat_observation"], "unavailable")


if __name__ == "__main__":
    unittest.main()

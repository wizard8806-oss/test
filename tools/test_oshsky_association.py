"""Adversarial timing and identity examples using only in-memory symbols."""
from dataclasses import replace
import unittest

from oshsky_gateway_lab.association import (FIELDS, SIZES, Receipt, Sample,
                                           SettingTrial, admit_length, compare_cycle)
from oshsky_gateway_lab.zero_stream import ReadStream, Rejected
from test_oshsky_zero_stream import LEAD, request, response


class Association(unittest.TestCase):
    def test_cost_of_prefix_guards(self):
        expected = {
            0: (16, 18, 18, ()),
            1: (14, 17, 17, (8,)),
            2: (12, 16, 16, (4, 8)),
            17: (0, 8, 8, (2, 3, 4, 5, 7, 8, 11, 12, 14, 18)),
        }
        for window, result in expected.items():
            self.assertEqual(compare_cycle(window), result)
            self.assertEqual(compare_cycle(window, leading_zero=False), expected[0])

    def test_fragmented_stream_against_cycle_counts(self):
        # Only length and prefix are exposed to the guard. Index j is the
        # test oracle, never an input to the policy decision.
        for prefix in (b"", LEAD):
            tally = {k: [0, 0, 0] for k in (0, 1, 2, 17)}
            for i, size in enumerate(SIZES):
                history = SIZES[i+1:] + SIZES[:i]
                for j, actual in enumerate(SIZES + (size,)):
                    stream = ReadStream()
                    stream.request(request((size - 5) // 2), 0)
                    data = response((actual - 5) // 2, 300 + j)
                    self.assertIsNone(stream.reply(prefix + data[:1], 80))
                    try:
                        frame = stream.reply(data[1:], 390)
                    except Rejected:
                        self.assertNotEqual(actual, size)
                        continue
                    self.assertEqual(frame, data)
                    for k, counts in tally.items():
                        if admit_length(len(frame), size, history, leading_zero=bool(prefix), window=k):
                            counts[2 if j == i else 1 if j == len(SIZES) else 0] += 1
            for k, counts in tally.items():
                self.assertEqual(tuple(counts), compare_cycle(k, leading_zero=bool(prefix))[:3])

    def test_restart_is_not_a_clean_history(self):
        self.assertFalse(admit_length(7, 7, (45,), leading_zero=True, window=2))
        self.assertFalse(admit_length(57, 57, (), leading_zero=True, window=1))
        for window in (-1, 18, 1.0, True):
            with self.assertRaises(ValueError):
                compare_cycle(window)

    def test_partial_non_read_input_is_never_forwarded(self):
        # No write frames. Only deliberately truncated, unsupported input.
        for kind in (6, 16):
            stream = ReadStream()
            self.assertIsNone(stream.request(bytes([1, kind]), 0))
            with self.assertRaises(Rejected):
                stream.tick(5000)


def cases():
    for field in FIELDS:
        for kind in ("FC06", "FC16"):
            trial = SettingTrial(field, 42, kind)
            receipt = Receipt(field, kind, 42 if kind == "FC06" else 1)
            yield trial, receipt, Sample(field, 42, True)


class SettingOutcomes(unittest.TestCase):
    def test_preexisting_uncertainty_blocks_action(self):
        for trial, _, _ in cases():
            self.assertFalse(trial.begin(clear=False))
            self.assertFalse(trial.begin(clear=True))
            self.assertEqual((trial.state, trial.attempts), ("blocked", 0))

    def test_once_and_only_a_value_observation(self):
        for trial, receipt, sample in cases():
            self.assertTrue(trial.begin(clear=True))
            self.assertFalse(trial.begin(clear=True))
            self.assertEqual(trial.observe(receipt, 300), "await_sample")
            self.assertFalse(trial.begin(clear=True))
            self.assertEqual(trial.observe(sample, 900), "value_seen")
            self.assertFalse(trial.begin(clear=True))
            self.assertEqual(trial.attempts, 1)

    def test_loss_is_indistinguishable_and_late_data_cannot_retry(self):
        for trial, receipt, sample in cases():
            results = {}
            for delivered in (True, False):
                # The fake device's memory is invisible to the observer.
                with self.subTest(field=trial.field, kind=trial.kind, delivered=delivered):
                    memory = {trial.field: 41}
                    t = SettingTrial(trial.field, trial.target, trial.kind)
                    if t.begin(clear=True) and delivered:
                        memory[trial.field] = trial.target
                    self.assertEqual(t.observe(None, 4999), "await_receipt")
                    self.assertEqual(t.observe(None, 5000), "unknown")
                    self.assertFalse(t.begin(clear=True))
                    self.assertEqual(t.observe(receipt, 5300), "unknown")
                    stored = memory[trial.field]
                    t.observe(replace(sample, value=stored), 5700)
                    results[stored] = t.state, t.attempts
            self.assertEqual(results, {41: ("unknown", 1), 42: ("unknown", 1)})

    def test_faults_after_a_single_action(self):
        for trial, receipt, sample in cases():
            invalid = (
                (replace(receipt, field="other"), "unknown"),
                (replace(receipt, kind="wrong"), "unknown"),
                (replace(receipt, echo=99), "unknown"),
                (replace(receipt, prefixed=True), "unknown"),
                (replace(receipt, intact=False), "unknown"),
                (replace(receipt, exception=True), "exception"),
                ("disconnect", "unknown"), (sample, "unknown"),
            )
            for event, outcome in invalid:
                t = SettingTrial(trial.field, trial.target, trial.kind)
                t.begin(clear=True)
                self.assertEqual(t.observe(event, 100), outcome)
                self.assertEqual(t.observe(sample, 102), outcome)
                self.assertFalse(t.begin(clear=True))
                self.assertEqual(t.attempts, 1)

    def test_confirmation_failures(self):
        for trial, receipt, sample in cases():
            for event, at, expected in (
                (receipt, 200, "unknown"),  # duplicate
                (replace(sample, value=43), 200, "mismatch"),
                (replace(sample, usable=False), 200, "unknown"),
                (replace(sample, field="other"), 200, "unknown"),
                (sample, 99, "unknown"), (sample, 5100, "unknown"),
                ("disconnect", 200, "unknown"), (None, 5100, "unknown"),
            ):
                t = SettingTrial(trial.field, trial.target, trial.kind)
                t.begin(clear=True)
                t.observe(receipt, 100)
                self.assertEqual(t.observe(event, at), expected)
                self.assertFalse(t.begin(clear=True))
                self.assertEqual(t.attempts, 1)

    def test_old_receipt_and_matching_old_value(self):
        initial_matches = stale_matches = 0
        for trial, receipt, sample in cases():
            genuine = SettingTrial(trial.field, trial.target, trial.kind)
            genuine.begin(clear=True)
            genuine.observe(receipt, 100)
            initial_matches += genuine.observe(sample, 300) == "value_seen"
            old = replace(receipt, echo=41 if trial.kind == "FC06" else 1)
            trial.begin(clear=True)
            trial.observe(old, 300)
            self.assertEqual(trial.observe(sample, 400),
                             "unknown" if trial.kind == "FC06" else "value_seen")
            stale_matches += trial.state == "value_seen"
            # A previous action for the SAME target also defeats an echo.
            same = SettingTrial(trial.field, trial.target, trial.kind)
            same.begin(clear=True)
            same.observe(receipt, 100)
            self.assertEqual(same.observe(sample, 200), "value_seen")
            stale_matches += same.state == "value_seen"
        self.assertEqual((initial_matches, stale_matches), (12, 18))

    def test_stream_loss_cannot_be_cleared_by_a_later_event(self):
        for trial, receipt, sample in cases():
            trial.begin(clear=True)
            trial.observe("disconnect", 50)
            trial.observe("reconnect", 100)
            trial.observe(receipt, 150)
            trial.observe(sample, 200)
            self.assertFalse(trial.begin(clear=True))
            self.assertEqual((trial.state, trial.attempts), ("unknown", 1))

    def test_identifier_reuse_breaks_the_hypothetical_guard(self):
        # If the source reuses a number after restart, stale observations
        # can still satisfy both comparisons. This is *not* an RTU feature.
        trial = SettingTrial("auto", 42, "FC06", request_id=12)
        trial.begin(clear=True)
        trial.observe(Receipt("auto", "FC06", 42, 12), 300)
        trial.observe(Sample("auto", 42, True, 12), 500)
        self.assertEqual(trial.state, "correlated_in_model")

    def test_hypothetical_source_returns_operation_identity(self):
        # Both observations must originate with the same identified operation.
        # A filter cannot assign this information when bytes reach its input.
        for trial, receipt, sample in cases():
            for first in (None, 11, 12):
                for second in (None, 11, 12):
                    t = SettingTrial(trial.field, trial.target, trial.kind, request_id=12)
                    t.begin(clear=True)
                    t.observe(replace(receipt, request_id=first), 200)
                    t.observe(replace(sample, request_id=second), 800)
                    self.assertEqual(t.state, "correlated_in_model" if first == second == 12 else "unknown")
                    self.assertEqual(t.attempts, 1)


if __name__ == "__main__":
    unittest.main()

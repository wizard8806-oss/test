"""Dry runs with in-memory callbacks only, no adapter or controller."""
import csv
import io
import unittest
from unittest.mock import Mock, patch

import oshsky_panel_start as panel
import oshsky_drive_sim as sim
from test_oshsky_drive_sim import Port, request


class TestStart(unittest.TestCase):
    def test_only_after_prompt_and_final_check(self):
        calls = []
        with patch.object(panel, "_prompt", lambda: calls.append("click") or 3.0), \
                patch.object(panel, "monotonic", return_value=3.1):
            result = panel.start_when_ready(lambda: calls.append("check") or True,
                                            lambda: calls.append("run") or 42)
        self.assertEqual(calls, ["click", "check", "run"])
        self.assertEqual(result, 42)

    def test_expired_busy_or_ambiguous(self):
        run = Mock()
        for idle, delay in ((False, 0), (None, 0), (1, 0), (True, 5), (True, 60)):
            with self.subTest(idle=idle, delay=delay), \
                    patch.object(panel, "_prompt", return_value=0), \
                    patch.object(panel, "monotonic", return_value=delay), \
                    self.assertRaises(panel.Cancelled):
                panel.start_when_ready(lambda: idle, run)
        run.assert_not_called()

    def test_cancelled_or_no_desktop(self):
        check, run = Mock(), Mock()
        for error in (panel.Cancelled, OSError):
            with patch.object(panel, "_prompt", side_effect=error), self.assertRaises(error):
                panel.start_when_ready(check, run)
        check.assert_not_called()
        run.assert_not_called()

    def test_no_retry_if_responder_stops(self):
        run = Mock(side_effect=RuntimeError)
        with patch.object(panel, "_prompt", return_value=0), \
                patch.object(panel, "monotonic", return_value=1), self.assertRaises(RuntimeError):
            panel.start_when_ready(lambda: True, run)
        run.assert_called_once_with()


class TestLog(unittest.TestCase):
    def test_log_saved_before_exception_is_caught(self):
        valid = request()
        for frame, delay, waiting, reason in (
                (valid[:3], .008, 0, "request length 3/8"),
                (valid[:-1] + bytes([valid[-1] ^ 1]), .008, 0, "request CRC mismatch"),
                (valid, .031, 0, "request assembly timeout"),
                (valid, .008, 1, "traffic before response"),
                (request(fn=6), .008, 0, "outside the r1m/r1q read table")):
            main, events = io.StringIO(), io.StringIO()
            port = Port(frame, valid, waiting=waiting)
            with self.subTest(reason=reason), self.assertRaises(sim.UnexpectedFrame), \
                    patch.object(sim.time, "monotonic", side_effect=[0, 0, 0, delay]), \
                    panel.PanelLog(main, events) as log:
                sim.listen(port, log, 1, 0)
            self.assertEqual(port.sent, [])
            self.assertEqual(next(csv.DictReader(io.StringIO(main.getvalue())))["status"], reason)
            rows = list(csv.reader(io.StringIO(events.getvalue())))
            self.assertEqual([r[1:] for r in rows], [["stop", reason, ""]])

    def test_successful_replies_are_timed_then_failure_stops(self):
        main, events = io.StringIO(), io.StringIO()
        port = Port(request(), request(2), request()[:1])
        with self.assertRaises(sim.UnexpectedFrame), panel.PanelLog(main, events) as log:
            sim.listen(port, log, 2, 0)
        self.assertEqual(len(port.sent), 2)
        rows = list(csv.reader(io.StringIO(events.getvalue())))
        self.assertEqual([r[1] for r in rows], ["first_reply", "stop"])
        self.assertTrue(rows[0][3] <= rows[1][3] <= rows[1][0])
        self.assertEqual(rows[1][2], "request length 1/8")

    def test_no_activity_and_wrapper_errors(self):
        events = io.StringIO()
        with panel.PanelLog(io.StringIO(), events):
            pass
        self.assertIn(",finished,,", events.getvalue())
        for detail in ("reply deadline exceeded", "device info"):
            events = io.StringIO()
            with self.assertRaises(OSError), panel.PanelLog(io.StringIO(), events):
                raise OSError(detail)
            self.assertIn("OSError" if detail == "device info" else detail, events.getvalue())
            self.assertNotIn("device info", events.getvalue())


if __name__ == "__main__":
    unittest.main()

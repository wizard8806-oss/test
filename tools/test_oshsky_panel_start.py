"""Dry runs with in-memory callbacks only, no adapter or controller."""
import csv
import ctypes
import io
import unittest
from unittest.mock import Mock, patch

import oshsky_panel_start as panel
import oshsky_drive_sim as sim
from test_oshsky_drive_sim import Port, request


class TestWindowsDialog(unittest.TestCase):
    def setUp(self):
        self.user = Mock()
        self.user.SetTimer.return_value = 1
        self.user.GetDlgItem.return_value = 42
        self.user.GetKeyState.return_value = 0
        self.user.EndDialog.side_effect = lambda hwnd, result: result
        self.enterContext(patch.object(ctypes, "WinDLL", return_value=self.user, create=True))
        self.enterContext(patch.object(ctypes, "WINFUNCTYPE", return_value=lambda f: f, create=True))
        self.enterContext(patch.object(panel.sys, "platform", "win32"))

    def dispatch(self, message, command, sender, elapsed=1):
        def dialog(instance, data, owner, handler, arg):
            if handler(7, 0x110, 0, 0) != 1:
                return 2
            return handler(7, message, command, sender)

        self.user.DialogBoxIndirectParamW.side_effect = dialog
        with patch.object(panel, "monotonic", side_effect=[0, elapsed]):
            return panel._prompt()

    def test_only_the_start_button_in_time(self):
        self.assertEqual(self.dispatch(0x111, 101, 42), 1)
        self.user.SetTimer.assert_called_once_with(7, 1, 120000, None)
        for event in [(0x10, 0, 0), (0x113, 1, 0), (0x111, 2, 0), (0x111, 1, 0),
                      (0x111, 101, 0), (0x111, 101, 43), (0x111, 101, 42, 120)]:
            with self.subTest(event=event), self.assertRaises(panel.Cancelled):
                self.dispatch(*event)

    def test_held_keys_timer_failure_and_absent_window(self):
        for key in (13, 32):
            self.user.GetKeyState.side_effect = lambda vk: -1 if vk == key else 0
            with self.subTest(key=key), self.assertRaises(panel.Cancelled):
                self.dispatch(0x111, 101, 42)
        self.user.GetKeyState.side_effect = None
        self.user.SetTimer.return_value = 0
        with self.assertRaises(panel.Cancelled):
            self.dispatch(0x111, 101, 42)
        self.user.DialogBoxIndirectParamW.side_effect = None
        for result in (-1, 0, 101):
            self.user.DialogBoxIndirectParamW.return_value = result
            with self.subTest(result=result), self.assertRaises(panel.Cancelled):
                panel._prompt()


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

    def test_protection_window(self):
        template = panel._dialog_template(True)
        for label in ("Ошский · Проверка связи ПЧ", "Старт проверки", "Отмена", "Port 0", "Port 3"):
            self.assertIn(label.encode("utf-16-le"), template)
        self.assertNotIn("Старт экрана".encode("utf-16-le"), template)
        with patch.object(panel.sys, "platform", "win32"), \
                patch.object(panel, "_windows_prompt", return_value=4) as ask, \
                patch.object(panel, "monotonic", return_value=4.2):
            run = Mock()
            panel.start_when_ready(lambda: True, run, protection=True)
            run.assert_called_once_with()
            ask.assert_called_once_with(True)
            ask.side_effect = panel.Cancelled
            with self.assertRaises(panel.Cancelled):
                panel.start_when_ready(lambda: True, run, protection=True)
            run.assert_called_once_with()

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

    def test_outages_during_guarded_trial(self):
        blocks = ((16, 28, 3), (43, 55, 1), (70, 82, 2), (97, 109, 4), (124, 136, 0))
        for a, b, target in blocks:
            for unit, addr, count in sim.BLOCKS:
                req = request(unit, addr, count)
                port = Port(req, req, req)
                main, events = io.StringIO(), io.StringIO()
                clock = [0]
                muted = target in (unit, 0)
                for t in (a-.2, a, b):
                    clock.extend([t, t, t+.008, t+.108])
                    if t != a or not muted:
                        clock.append(t+.108)
                with patch.object(sim.time, "monotonic", side_effect=clock+[150]), \
                        patch.object(sim.time, "sleep"), panel.PanelLog(main, events) as log:
                    totals = sim.listen(port, log, 150, .1, loss_trial=True)
                sent = 2 if muted else 3
                self.assertEqual(port.sent, [sim.answer(req)]*sent)
                self.assertEqual(sum(totals), sent if count == 7 else 0)
                self.assertEqual([r["status"] for r in csv.DictReader(io.StringIO(main.getvalue()))],
                                 ["sent", "silent" if muted else "sent", "sent"])
                self.assertEqual([r[1] for r in csv.reader(io.StringIO(events.getvalue()))],
                                 ["first_reply", "finished"])

    def test_trial_does_not_hide_errors(self):
        for req, wait, now in ((request(3, fn=6), 0, 17.108), (request(3)[:4], 0, 17.108),
                               (request(3), 1, 17.108), (request(1), 0, 17.131)):
            port = Port(req, request(), waiting=wait)
            with patch.object(sim.time, "monotonic", side_effect=[0, 17, 17, 17.008, now, now]), \
                    patch.object(sim.time, "sleep"), self.assertRaises(sim.UnexpectedFrame):
                sim.listen(port, io.StringIO(), 150, .1, loss_trial=True)
            self.assertFalse(port.sent)
            self.assertEqual(next(port.frames), request())
        for opts in ((300, .1, True), (150, 0, True), (150, .1, 1)):
            with self.assertRaises(ValueError):
                sim.listen(Port(), io.StringIO(), *opts[:2], loss_trial=opts[2])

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
